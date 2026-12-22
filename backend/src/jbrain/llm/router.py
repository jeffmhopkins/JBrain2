"""Task-profile routing: every LLM call happens under a named task.

OWNER DECISION (recorded verbatim): every LLM call happens under a named task
profile. Tasks include agent.turn, entity.disambiguate, fact.adjudicate,
correction_note.extract, vision.ocr, vision.caption. Each task maps to
"provider:model" and is INDIVIDUALLY configurable. Config via pydantic-settings: a
JBRAIN_LLM_TASKS env var holding a JSON object of overrides ({"agent.turn":
"local:gpt-oss-120b"}) merged over the defaults.

Every model runs on the box (owner, 2026-12-19: the cloud providers are gone). `local` is
the only provider; a task with no route of its own runs on the model `agent.turn` runs on,
the one the operator picked and the WarmKeeper keeps warm (`_follows_primary`).
"""

import asyncio
import contextlib
import dataclasses
import time
from collections.abc import (
    AsyncGenerator,
    AsyncIterator,
    Awaitable,
    Callable,
    Coroutine,
    Mapping,
    Sequence,
)
from typing import Any, Protocol

import httpx
import structlog

from jbrain import box_events, model_calls
from jbrain.config import Settings
from jbrain.llm import cache_capture, gufo_cache, local_catalog, model_sampling, prefill, slot_roles
from jbrain.llm import engine as engines
from jbrain.llm import kv_pool_guard as kv_pool_guard_mod
from jbrain.llm import kv_prefix as kv_prefix_mod
from jbrain.llm import live as live_parts
from jbrain.llm.engine_effort import EngineEfforts
from jbrain.llm.errors import LlmBadResponseError, LlmError, LlmStreamTruncatedError
from jbrain.llm.openai_compat import OpenAiCompatClient
from jbrain.llm.providers import REASONING_DEFAULT
from jbrain.llm.slot_map import SlotPlacer
from jbrain.llm.slot_roles import SlotRole
from jbrain.llm.types import (
    DEFAULT_MAX_TOKENS,
    AssistantMessage,
    LlmClient,
    LlmImage,
    LlmMessage,
    LlmResult,
    LlmTool,
    LlmTurn,
    LlmUsage,
    LlmVideo,
    PromptProgress,
    ReasoningChunk,
    Sampling,
    StopReason,
    StreamPart,
    TextChunk,
    ToolCallChunk,
    ToolResultMessage,
    UsageRecorder,
)

log = structlog.get_logger()

# The static route of every task and tier: the generic `local` served name
# (`Settings.local_llm_model`'s default). It is a floor, not a pick — a task with no stored or
# env route of its own follows `agent.turn` (`_follows_primary`), and `build_router` swaps in
# the model the box actually serves (`box_default_model`).
DEFAULT_LOCAL_MODEL = "local"
DEFAULT_SPEC = f"local:{DEFAULT_LOCAL_MODEL}"

TASK_DEFAULTS: dict[str, str] = {
    "entity.disambiguate": DEFAULT_SPEC,
    "fact.adjudicate": DEFAULT_SPEC,
    "correction_note.extract": DEFAULT_SPEC,
    "vision.ocr": DEFAULT_SPEC,
    "vision.caption": DEFAULT_SPEC,
    # The tool-using personal agent's turn (docs/reference/ASSISTANT.md). Strong tier by
    # default — agent reasoning over tools is the high-stakes path.
    "agent.turn": DEFAULT_SPEC,
    # jerv's `analyze_image` tool: a vision read the turn delegates so a text-only
    # agent model (e.g. local gpt-oss) can still "see" an attached/generated image.
    # An operator with a text-only primary model points it at a local vision model
    # (local:qwen3-vl-30b-a3b).
    "agent.vision": DEFAULT_SPEC,
    # Guided-intake materialization: read a captured submission's UNTRUSTED transcript
    # and propose per-claim leaves for the owner to approve (docs/archive/GUIDED_INTAKE_PLAN.md).
    # Strong tier — it reasons over adversarial input behind a strict data/instruction
    # boundary, so the attribution it can influence is the leaf TEXT only.
    "intake.materialize": DEFAULT_SPEC,
    # analyze_video's reduce step: fold a clip's frame-caption + transcript timeline
    # into one summary (docs/archive/VIDEO_ANALYSIS_PLAN.md). Text-only — the per-frame
    # captioning is the separate `agent.vision` route. Individually routable so the
    # summary can run on a cheaper/local model than the vision pass.
    "video.summarize": DEFAULT_SPEC,
    # Titling a deep-research report (external.report_titler): distill a run's raw question
    # into a short Research Library heading. It FOLLOWS agent.turn (`_FOLLOW_PRIMARY_MODEL`),
    # so this default is just the fresh-box fallback — a re-routed agent.turn (e.g. to a local
    # model) carries the title with it, closing the "off-box title on a local box" gap.
    #
    "research.title": DEFAULT_SPEC,
    # Naming a chat from its first message (agent/chat_title.py), beside the turn. It once
    # followed agent.turn into the interactive slot and evicted the primed prefix; it now runs
    # in the small slot like the song title, so it costs the turn nothing (TOOL_CATALOG_PLAN T1).
    "session.title": DEFAULT_SPEC,
    # Naming a track from the Music launcher (music/title.py): a song title from its lyrics, or
    # its style when instrumental. It follows agent.turn like the report title and runs in the
    # small slot, so it never evicts the chat's primed prefix. jerv's own tracks need no call:
    # the make-music tool takes the title jerv gives it mid-turn.
    "music.title": DEFAULT_SPEC,
    # Checking a sung track against its lyrics (music/lyric_check.py): the model settles which
    # doubtful lines the timed whisper transcript shows were sung. Like the title it follows
    # agent.turn in the small slot, so it never evicts the chat's primed prefix.
    "music.lyrics": DEFAULT_SPEC,
    # A stray foreign-script word in a streamed answer (agent/script_guard.py): one low-tier
    # one-shot names what the marked run meant. It follows agent.turn in the small slot, so the
    # repair runs on the model the owner is talking to and never evicts the chat's prefix.
    "agent.script_repair": DEFAULT_SPEC,
    # One step of jerv's `browse` sub-agent (docs/plans/BROWSER_AGENT_PLAN.md B1): read the
    # pruned page, pick one browser action. Its own task so the ledger and logs tell browsing
    # apart from chat, and so TASK_ROLES can pin it to the research slot rather than jerv's.
    # It FOLLOWS agent.turn (`_FOLLOW_PRIMARY_MODEL`): the browse loop runs on the model the
    # owner chats with, even when it has a stored pick of its own.
    "browse.step": DEFAULT_SPEC,
    # The nightly tool-use review (docs/reference/TOOL_USE_REVIEW.md): read a stored agent
    # conversation for tool-calling mistakes, then write the weekly report's prose. It FOLLOWS
    # agent.turn (`_FOLLOW_PRIMARY_MODEL`) so it runs on the box's own model, and the job
    # refuses to run at all when that route leaves the box (the transcripts hold firewalled data).
    "agent.tool_review": DEFAULT_SPEC,
    # The Phase-6 wiki builder (docs/plans/PHASE6_WIKI_PLAN.md): `wiki.rewrite` drafts a
    # type-guided article from an entity's cited facts; `wiki.ground` is the strict
    # grounding verifier (the entity graph wins on conflict). Without these the
    # builder's router.complete() raises `unknown LLM task` and every build aborts.
    # Individually routable so an on-box operator can point them at a local model.
    "wiki.rewrite": DEFAULT_SPEC,
    "wiki.ground": DEFAULT_SPEC,
    # The Phase-6 wiki HEALTH sweep (docs/archive/WIKI_LINT_PLAN.md, Wave B):
    # `wiki.lint.contradiction` adjudicates whether two firewall-compatible subjects' facts
    # contradict; `wiki.lint.stale` judges whether an article frames a superseded fact as current.
    # Metered against the SEPARATE wiki-lint budget; individually routable to a local model.
    "wiki.lint.contradiction": DEFAULT_SPEC,
    "wiki.lint.stale": DEFAULT_SPEC,
    # The archivist's `triage_inbox` sweep (docs/archive/EMAIL_ARCHIVIST_PLAN.md): classify a
    # batch of inbox emails into priority buckets from sender/subject/snippet alone.
    # The prompt declares the `low` tier (a cheap one-shot judgment over many emails);
    # individually routable so an on-box operator can point it at a local model.
    "triage.classify": DEFAULT_SPEC,
    # JPet — the family wall pet (docs/archive/JPET_PLAN.md). `pet.turn` answers a child
    # in character; `pet.thought` is the idle daydream. Cheap and snappy; an on-box
    # operator points these at the local model via the JPet settings card so the pet
    # never spends API budget and always takes second seat.
    "pet.turn": DEFAULT_SPEC,
    "pet.thought": DEFAULT_SPEC,
    # `pet.statue` sculpts a voxel model of a requested subject for the wall's field
    # "build a statue of X". Reasoning-bound (it plans a recognizable 3D shape voxel by
    # voxel), so it defaults to the strong model + high effort; individually routable so an
    # on-box operator can point it at a local reasoning model like the other pet tasks.
    "pet.statue": DEFAULT_SPEC,
}

# Each task's DEFAULT reasoning effort — the Settings bucket it sits in, so a fresh
# box is "right by default" and a stored per-task effort is a deliberate override.
# One source of truth for both the router (what it sends) and the settings screen
# (what it shows). Buckets: high = async, reasoning-bound, correctness-critical work
# (the knowledge-graph arbiters); low = deterministic one-shots; medium = everything
# else that thinks. The vision tasks sit in no bucket; their default is set below.
TASK_REASONING_BUCKET: dict[str, str] = {
    # High reasoning
    "fact.adjudicate": "high",
    "wiki.ground": "high",
    "wiki.lint.contradiction": "high",
    "wiki.lint.stale": "high",
    "pet.statue": "high",
    # Medium reasoning
    "agent.turn": "medium",
    "correction_note.extract": "medium",
    "video.summarize": "medium",
    "wiki.rewrite": "medium",
    "intake.materialize": "medium",
    # Async, and a wrong merge corrupts the entity graph for every later note, so it thinks at
    # the model's default rather than racing a low budget (owner, 2026-12-21).
    "entity.disambiguate": "medium",
    # Low reasoning
    "research.title": "low",
    "session.title": "low",
    "music.title": "low",
    "music.lyrics": "low",
    "agent.script_repair": "low",
    # One click per call: medium sent no level, so Flash-Next fell to its template's xhigh and
    # thought for up to a minute per click (BROWSER_AGENT_PLAN.md B1, 2026-10-05).
    "browse.step": "low",
    "triage.classify": "low",
    "pet.turn": "low",
    "pet.thought": "low",
}

# The deviations the router must ACTIVELY put on the wire. Medium is omitted on
# purpose: it is the reasoning model's own built-in default, and pinning it would
# override the sub-agent spawner's contract that "no chosen effort → the child
# model's default" (a plain child must reach the client with reasoning_effort=None).
# So a medium-bucket task resolves to None and lets the model use its native medium.
TASK_REASONING_DEFAULTS: dict[str, str] = {
    task: effort for task, effort in TASK_REASONING_BUCKET.items() if effort != "medium"
}

# The settings screen's role groups ("tiers"): the three reasoning buckets plus vision. A
# per-engine reasoning level can be set on a tier and every task in it inherits it unless it
# has its own (jbrain.llm.engine_effort). Not the prompt `strength` tiers below — those pick a
# MODEL; these only group tasks for the effort a picked model runs at.
# "code" is code mode's two roles: not router tasks (the jcode proxy forwards the sandbox's
# own requests, nothing here routes them), but they run on the engine's model all the same, so
# the owner sets their level beside the rest (api.jcode_llm applies it).
CODE_TIER = "code"
EFFORT_TIERS: tuple[str, ...] = ("high", "medium", "low", "vision", CODE_TIER)

# Code mode's roles as engine-effort task keys: the executor is grok's default model, the
# planner its `plan` subagent. The proxy tells them apart by the model a request names.
JCODE_EXECUTOR_TASK = "jcode.executor"
JCODE_PLANNER_TASK = "jcode.planner"
CODE_TASKS: tuple[str, ...] = (JCODE_EXECUTOR_TASK, JCODE_PLANNER_TASK)


def is_vision_task(task: str) -> bool:
    """A task that sends image content, so it needs a vision-capable model."""
    return task.startswith("vision.") or task == "agent.vision"


# The vision tasks have no bucket, and once sent no level at all: right for the old vision
# models, which had no thinking channel, but a thinking vision model (Qwen4) then ran every OCR
# and caption at its template's own level while the settings screen showed REASONING_DEFAULT.
# A caption or a transcription needs little thought, so they are sent the level shown.
TASK_REASONING_DEFAULTS |= {
    task: REASONING_DEFAULT for task in TASK_DEFAULTS if is_vision_task(task)
}


def task_tier(task: str) -> str | None:
    """The role group `task` sits in on the settings screen, or None for a task in none. The
    hidden title task counts as low: it follows the chat MODEL but keeps its own low effort."""
    if task in CODE_TASKS:
        return CODE_TIER
    if is_vision_task(task):
        return "vision"
    return TASK_REASONING_BUCKET.get(task)


# The one task whose model is "the model the operator is using" — the chat agent's turn.
_PRIMARY_MODEL_TASK = "agent.turn"
# Tasks that FOLLOW the primary chat model instead of carrying their own routing: the report
# title and the browse sub-agent's step. A fresh box runs them wherever `agent.turn` runs (same
# TASK_DEFAULTS spec, so unchanged out of the box), and the moment the operator re-routes
# `agent.turn` — e.g. points it at a local model — they move with it, with no separate override
# to remember (the gap that left `research.title` alone on the off-box default on a local-only
# box). They keep their OWN reasoning effort, and an explicit per-task pin still wins over the
# follow (see `_resolve_live`). A prompt that passes a `strength` tier opts out.
_FOLLOW_PRIMARY_MODEL = frozenset(
    {
        "research.title",
        "session.title",
        "music.title",
        "music.lyrics",
        "browse.step",
        "agent.script_repair",
        "agent.tool_review",
    }
)

# Capability tiers (a prompt's `strength:`) → "provider:model". A prompt names a
# tier, never a model, so swapping the model behind a tier is config, not a
# prompt edit (docs/reference/ANALYSIS.md "Privacy routing"). Today every tier resolves to
# the same default as the tasks; the "embedding" tier is served by the embed
# container, not this completion router, so it is not listed here.
TIER_DEFAULTS: dict[str, str] = {
    "high": DEFAULT_SPEC,
    "low": DEFAULT_SPEC,
    "vision": DEFAULT_SPEC,
}

PROVIDERS = (local_catalog.LOCAL_PROVIDER,)

# Below this a prompt is mostly chat-template overhead, whose tokens have no characters behind
# them in the estimate; calibrating on it would skew the ratio for the long prompts caps guard.
_MIN_CALIBRATION_TOKENS = 2048

JSON_NUDGE = (
    "\n\nYour previous reply was not valid JSON."
    " Return only valid JSON matching the requested schema — no prose, no code fences."
)


def spec_on_engine(spec: str, engine: engines.Engine, fallback_spec: str) -> str:
    """The spec a stored/default `spec` actually runs as on `engine` — the module-level twin
    of `LlmRouter._on_engine` for callers that resolve a spec without a router (the chat
    capabilities read). A local spec of the other engine becomes the active engine's sole
    model, or `fallback_spec` (the task default) when it has none."""
    provider, _, model = spec.partition(":")
    if provider != local_catalog.LOCAL_PROVIDER:
        return spec
    mapped = local_catalog.remap_for_engine(model, engine)
    if mapped is not None:
        return f"{provider}:{mapped}"
    return fallback_spec


def context_window_for_spec(spec: str, engine: engines.Engine) -> int:
    """The total context window for a raw "provider:model" spec, WITHOUT resolving
    live overrides — the spec-based twin of LlmRouter.context_window. The capabilities
    endpoint uses it to seed the composer's context meter before the first turn, so the
    window reads consistently with the vision flag (both off the same resolved spec).
    A local window comes from the catalog default; a live per-model `-c` override only
    takes effect once a turn actually streams (the meter corrects itself then).

    `engine` is the active engine, explicit because this is module-level: a local spec of
    the other engine reads as the model it is remapped onto (plan §4c)."""
    _provider, _, model = spec.partition(":")
    served = local_catalog.remap_for_engine(model, engine) or model
    pool = local_catalog.pool_of(served)
    if pool is not None:
        # The spec seeds the chat's meter, and the chat runs in the interactive slot.
        return pool.cap(slot_roles.SlotRole.INTERACTIVE)
    return local_catalog.context_window(served)


def _split_spec(label: str, spec: str) -> tuple[str, str]:
    provider, sep, model = spec.partition(":")
    if not sep or not provider or not model:
        raise LlmError(f"malformed LLM spec for {label!r}: {spec!r}")
    if provider not in PROVIDERS:
        raise LlmError(f"unknown LLM provider for {label!r}: {provider!r}")
    return provider, model


def warm_reasoning_effort(
    task: str, served_model: str, stored: str | None, engine_level: str | None = None
) -> str | None:
    """The reasoning effort a `task` turn would carry on a LOCAL `served_model` — for the
    gateway's load-time warm-up, which must render the exact prompt a routed turn will
    send (the effort lands in the prompt's leading tokens; see
    `openai_compat.apply_local_reasoning`). Mirrors `_resolve_live`'s stored-override-else-
    default fold, then its per-engine level (`engine_level`, the caller's resolution for the
    engine `served_model` runs on), then gates on the model itself: the model being LOADED is
    not always the model the task routes to, and a non-reasoning model must not carry the
    field."""
    effort = TASK_REASONING_DEFAULTS.get(task)
    if stored:
        effort = stored
    if engine_level is not None:
        effort = engine_level
    if not _reasoning_capable(local_catalog.LOCAL_PROVIDER, served_model):
        return None
    return effort


@dataclasses.dataclass
class _PinWatch:
    """What a streaming call reads back from its pin while it runs."""

    prompt_tokens: int = 0
    out_of_room: Callable[[], bool] = lambda: False


async def _aclose(stream: object) -> None:
    """Close a client stream early, so its HTTP request is dropped now rather than at GC."""
    aclose = getattr(stream, "aclose", None)
    if aclose is not None:
        await aclose()


def _replay_kw(replay: bool) -> dict[str, bool]:
    # Passed only when on, so a client call that replays nothing keeps its old shape.
    return {"replay_reasoning": True} if replay else {}


def _reasoning_capable(provider: str, model: str) -> bool:
    """Whether (provider, model) honors `reasoning_effort` / emits a thinking trace: a local
    reasoning model (gpt-oss/GLM/Qwen). A stored effort is dropped for anything else so a
    non-reasoning model never receives the param."""
    return provider == "local" and model in local_catalog.REASONING_SERVED_MODELS


# Task names this repo once routed and has since deleted. A stale pin naming one is
# DROPPED, never fatal — the only override map that is not editable from the PWA is the
# `JBRAIN_LLM_TASKS` env var in `/opt/jbrain2/.env`, on a box whose owner has no terminal
# (CLAUDE.md #10). `build_router` runs inside both the API lifespan and the worker, so a
# raise there is a box that comes back from Ops -> Update dead, unrecoverably. The
# DB-stored overrides need no such set: `_resolve_live` reads them per task
# (`overrides.get(task)`), so a stale stored key is already inert.
#
# No TIER has ever been retired, which is why `resolve_tiers` carries no twin; retiring
# one needs the same set, for the same reason.
RETIRED_TASKS: frozenset[str] = frozenset({"note.extract", "integrate.note"})


def _strongest_standard(settings: Settings, *, vision: bool) -> str | None:
    """The most capable provisioned standard-engine model (tool-calling first, then the
    largest), limited to models that see when `vision`; None when there is none."""
    candidates = [
        m
        for m in local_catalog.selected(settings.local_models)
        if engines.parse(m.engine) == engines.STANDARD and (m.supports_vision or not vision)
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda m: (m.supports_tools, m.size_gb)).served_model


def box_default_model(settings: Settings) -> str:
    """The served name an unrouted task runs as: the most capable standard-engine model the
    operator provisioned, else `local_llm_model` (the gateway's one generic model when none
    is). There is no off-box fallback, so the default must be a name the box's gateway answers
    to — a fresh box with nothing picked still chats, and on the strongest model it holds
    rather than a side-project tiny one. Flash-Next and Gufo remap it to their sole model at
    call time (`local_catalog.remap_for_engine`)."""
    return _strongest_standard(settings, vision=False) or settings.local_llm_model


def box_vision_model(settings: Settings) -> str | None:
    """Where a picture-sending task goes when the chat model it would follow cannot see: the
    most capable provisioned standard-engine model that does, or None when the box holds
    none (the task then keeps the chat model — there is nothing better to send it to)."""
    return _strongest_standard(settings, vision=True)


def follow_spec(task: str, agent_spec: str, settings: Settings) -> str:
    """The spec a task with no route of its own runs on: `agent.turn`'s, unless the task sends
    images and that model cannot see them — then the box's default vision model, so a picture
    never reaches a model with no projector (a gateway error a job would retry forever). The
    settings screen's twin of `LlmRouter._followed_route`."""
    provider, _, model = agent_spec.partition(":")
    vision_model = box_vision_model(settings)
    if (
        vision_model is not None
        and is_vision_task(task)
        and provider == local_catalog.LOCAL_PROVIDER
        and not local_catalog.supports_vision(model)
    ):
        return f"{local_catalog.LOCAL_PROVIDER}:{vision_model}"
    return agent_spec


def box_default_spec(settings: Settings) -> str:
    """`box_default_model` as the "provider:model" spec the settings screens fall back to."""
    return f"{local_catalog.LOCAL_PROVIDER}:{box_default_model(settings)}"


def live_overrides(overrides: Mapping[str, str]) -> dict[str, str]:
    """`overrides` without the entries naming a removed cloud provider
    (`local_catalog.RETIRED_PROVIDERS`), each logged. The router's `pinned` set is built
    from this too, so a dropped cloud pin leaves its task following `agent.turn` rather
    than pinned to the default."""
    kept: dict[str, str] = {}
    for key, spec in overrides.items():
        if local_catalog.retired_spec(spec):
            log.warning("llm.override_retired_provider", key=key, spec=spec)
            continue
        kept[key] = spec
    return kept


def resolve_tasks(
    overrides: Mapping[str, str], default_model: str = DEFAULT_LOCAL_MODEL
) -> dict[str, tuple[str, str]]:
    """Merge overrides over TASK_DEFAULTS and split each "provider:model".

    Strict on unknown tasks, unknown providers, and malformed specs — a typo
    in routing config should fail at startup, not silently fall back. A name in
    RETIRED_TASKS and a spec of a removed provider are the exceptions, and the
    asymmetry is deliberate: a typo is a config bug with no deployed history, while a
    retired name is config that WAS valid and would otherwise turn an update into an
    unbootable box.

    `default_model` is the served name the defaults run as (`Settings.local_llm_model`).
    """
    default = f"{local_catalog.LOCAL_PROVIDER}:{default_model}"
    merged = {task: default for task in TASK_DEFAULTS}
    for task, spec in live_overrides(overrides).items():
        if task in RETIRED_TASKS:
            log.warning("llm.task_override_retired", task=task, spec=spec)
            continue
        if task not in TASK_DEFAULTS:
            raise LlmError(f"unknown LLM task in overrides: {task!r}")
        merged[task] = spec
    return {task: _split_spec(task, spec) for task, spec in merged.items()}


def resolve_tiers(
    overrides: Mapping[str, str], default_model: str = DEFAULT_LOCAL_MODEL
) -> dict[str, tuple[str, str]]:
    """Merge overrides over TIER_DEFAULTS and split each "provider:model".
    Strict on unknown tiers, same as task resolution, and as tolerant of a retired provider."""
    default = f"{local_catalog.LOCAL_PROVIDER}:{default_model}"
    merged = {tier: default for tier in TIER_DEFAULTS}
    for tier, spec in live_overrides(overrides).items():
        if tier not in TIER_DEFAULTS:
            raise LlmError(f"unknown LLM tier in overrides: {tier!r}")
        merged[tier] = spec
    return {tier: _split_spec(tier, spec) for tier, spec in merged.items()}


class LocalAdmitter(Protocol):
    """The one thing the router needs from residency: make room for a served model
    before it loads. `jbrain.llm.residency.ResidencyCoordinator` satisfies it; the
    router depends on this narrow shape (not the concrete class) so there's no import
    cycle and test fakes stay trivial. The router holds one unconditionally — an inert
    coordinator on a box with local hosting off — so a local load can never bypass admission and
    co-load past the unified-memory budget."""

    async def ensure_room(self, served_model: str) -> str | None: ...


def _reading(messages: Sequence[LlmMessage]) -> str:
    """What the model is eating while a turn sits in prefill, in the words the status line
    and the vitals row will show.

    "Your prompt" is only true on the first round. Every later round of a tool loop resends
    the same conversation, so the KV cache carries all of it and the ONLY thing the box has
    to read is the result that just came back — a fetched page is nine thousand tokens of it.
    The owner watched "Reading your prompt" through a 33 s wait that was the box reading a
    Wikipedia article it had fetched a second earlier, and said so: naming the wrong thing
    makes the wait look unexplained even when the box is telling the truth about there being
    one.

    The tool is named where one name covers the round, because "what web_fetch returned" is
    the sentence that answers the question. The results carry only their call ids, so the
    names come off the assistant turn that requested them."""
    last = messages[-1] if messages else None
    if not isinstance(last, ToolResultMessage) or not last.results:
        return "your prompt"
    prior = messages[-2] if len(messages) > 1 else None
    names = (
        {call.id: call.name for call in prior.tool_calls}
        if isinstance(prior, AssistantMessage)
        else {}
    )
    called = {name for result in last.results if (name := names.get(result.tool_call_id))}
    if len(called) == 1:
        return f"what {next(iter(called))} returned"
    return "what the tool returned" if len(last.results) == 1 else "what the tools returned"


def _keep_ram_kw(
    task: str, provider: str, model: str, *, chars: int, n_images: int, video_tokens: int
) -> dict[str, Any]:
    """`keep_ram` for a chat's own turn that may hold a checkpoint in Gufo's RAM cache
    (`gufo_cache.keeps_checkpoint`), and nothing otherwise, so a client without the keyword
    sees the old call. A one-off made under a chat's scope is another task. The chat's size is
    noted as an estimate before the call, since a stopped one never reports it."""
    if task != kv_prefix_mod.AGENT_TURN_TASK or provider != local_catalog.LOCAL_PROVIDER:
        return {}
    gufo_cache.note_size(
        slot_roles.estimate_prompt_tokens(
            model, chars=chars, n_images=n_images, video_tokens=video_tokens
        )
    )
    return {"keep_ram": True} if gufo_cache.keeps_checkpoint(model) else {}


def _note_chat_size(task: str, provider: str, usage: LlmUsage) -> None:
    if task == kv_prefix_mod.AGENT_TURN_TASK and provider == local_catalog.LOCAL_PROVIDER:
        gufo_cache.note_size(usage.input_tokens)


def _report(call: model_calls.Call, usage: LlmUsage) -> None:
    """Hand the server's usage to this call's vitals row. A zero is a provider that sent no
    usage, recorded as unknown rather than as an empty call."""
    call.usage(
        input_tokens=usage.input_tokens or None,
        output_tokens=usage.output_tokens or None,
        cached_tokens=usage.cached_tokens if usage.input_tokens else None,
        prompt_ms=usage.prompt_ms,
        decode_ms=usage.decode_ms,
        cache=usage.cache,
    )


# One `/slots` read for a call's prompt size; past it the call's own usage will do.
_PROMPT_READ_TIMEOUT_S = 5.0


def _prompt_reader(
    probe: prefill.SlotsReader | None,
    model: str,
    id_slot: int | None,
    call: model_calls.Call,
) -> Callable[[], Coroutine[Any, Any, None]] | None:
    """What a local call reads from the engine as it begins answering: its prompt size, so its
    running row has a prompt and a prefill speed before the usage that ends it."""
    if probe is None:
        return None

    async def read() -> None:
        try:
            async with asyncio.timeout(_PROMPT_READ_TIMEOUT_S):
                slots = await probe(model)
        except Exception:  # noqa: BLE001 — an instrument may never fail the call it narrates
            log.info("llm.prompt_size_unread", model=model, exc_info=True)
            return
        size = prefill.prompt_size(slots, id_slot)
        if size is not None:
            call.prompt_seen(input_tokens=size[0], cached_tokens=size[1])

    return read


async def _nothing_to_settle() -> None:
    """The prefill row a call with none closes."""


class _Live:
    """One call's narration, fed by its parts whichever entry point asked for them: the
    vitals row's first word and running output, and the end of the box's prefill row.

    Every provider call streams (`llm.live`), so a wiki rewrite and a chat turn are read the
    same way; before, only `converse_stream` was, and every other call read "reading the
    prompt… written 0" until its answer was whole."""

    def __init__(
        self,
        call: model_calls.Call,
        prefill_done: Callable[[], Awaitable[None]],
        stop_watch: Callable[[], None],
        read_prompt: Callable[[], Coroutine[Any, Any, None]] | None = None,
        streamed: prefill.StreamedPrefill | None = None,
    ) -> None:
        self.call = call
        self._prefill_done = prefill_done
        self._stop_watch = stop_watch
        self._read_prompt = read_prompt
        self._streamed = streamed
        self._prompt_task: asyncio.Task[None] | None = None
        self._settling: asyncio.Task[None] | None = None
        self.begun = False
        self._chars = 0

    async def begin(self) -> None:
        """The model answered. Prefill ended HERE, not when the call does: the row has to
        settle at the moment the wait it describes is over, or the status line reads
        "Reading your prompt…" for the whole answer (measured on the box)."""
        if not self.begun:
            self.begun = True
            if self._streamed is not None:
                # In the background: a hung database may cost the row, never the first word.
                self._settling = asyncio.create_task(self._settle_row(self._streamed))
            else:
                await self._prefill_done()
            if self._read_prompt is not None:
                # In the background: a `/slots` read waits out a batch, and the stream it
                # describes must not.
                self._prompt_task = asyncio.create_task(self._read_prompt())
        self._stop_watch()

    def close(self) -> None:
        if self._prompt_task is not None and not self._prompt_task.done():
            self._prompt_task.cancel()

    async def _settle_row(self, streamed: prefill.StreamedPrefill) -> None:
        await streamed.stop()
        await self._prefill_done()

    async def settle(self) -> None:
        """The call is over, whether it answered or ended without a word (refused, cancelled):
        wait for its row to close. A cancel landing here leaves only that closing write."""
        if self._settling is not None:
            await asyncio.wait({self._settling})
        elif self._streamed is not None:
            await self._streamed.stop()

    async def part(self, part: StreamPart) -> None:
        if isinstance(part, PromptProgress):
            # Not an answer: the model is still reading. The engine has just said how big the
            # prompt is, so there is no slot left to go and ask.
            self._read_prompt = None
            self.call.prompt_seen(input_tokens=part.total, cached_tokens=part.cached)
            if self._streamed is not None and not self.begun:
                self._streamed.observe(part)
            return
        await self.begin()
        # Characters on any channel, at ~4 a token until the server's own count settles it.
        # Tool-call arguments are decoded tokens like any other: left out, a 30k-token
        # argument read as 549 written and 0.7 t/s on the vitals page.
        if isinstance(part, TextChunk | ReasoningChunk | ToolCallChunk):
            self._chars += len(part.text)
            self.call.progress(self._chars // 4)
            self.call.wrote(part.text)


class LlmRouter:
    """The single entry point for application LLM calls.

    Resolves task → (provider, model), delegates to the provider client, and
    owns the one JSON re-ask. Logs task/provider/model/usage per call — never
    prompt contents (notes are private data).
    """

    def __init__(
        self,
        clients: Mapping[str, LlmClient],
        tasks: Mapping[str, tuple[str, str]],
        recorder: UsageRecorder | None = None,
        tiers: Mapping[str, tuple[str, str]] | None = None,
        pinned: frozenset[str] = frozenset(),
        pinned_tiers: frozenset[str] = frozenset(),
        default_model: str = DEFAULT_LOCAL_MODEL,
        vision_model: str | None = None,
        overrides_loader: Callable[[], Awaitable[Mapping[str, Mapping[str, str]]]] | None = None,
        local_windows_loader: Callable[[], Awaitable[Mapping[str, int]]] | None = None,
        residency: LocalAdmitter | None = None,
        local_enabled: bool = True,
        slots_probe: prefill.SlotsReader | None = None,
        kv_prefix: "kv_prefix_mod.KvPrefixStore | None" = None,
        engine_loader: Callable[[], Awaitable[engines.Engine]] | None = None,
        admission_gate: Callable[[], Awaitable[bool]] | None = None,
        pool_guard: kv_pool_guard_mod.KvPoolGuard | None = None,
        engine_efforts_loader: Callable[[], Awaitable[EngineEfforts]] | None = None,
        slot_placer: SlotPlacer | None = None,
    ):
        self._clients = clients
        self._capture = cache_capture.CaptureGate()
        # Where a pooled call's slot comes from (jbrain.llm.slot_map): the api's disk store,
        # which keeps the slot map, or in the worker the broker that asks it. None: pooled
        # calls go unpinned.
        self._placer: SlotPlacer | None = slot_placer if slot_placer is not None else kv_prefix
        # The owner's reasoning levels for a non-Standard engine (jbrain.llm.engine_effort),
        # read through a short TTL cache. None -> every call keeps its Standard effort.
        self._engine_efforts_loader = engine_efforts_loader
        # Keeps a shared KV pool (Flash-Next) from overrunning under a pinned call, and
        # checks the live slot layout before an `id_slot` is trusted (jbrain.llm.kv_pool_guard).
        # None on a bare test router: pool calls are then pinned and capped off the catalog
        # alone.
        self._pool_guard = pool_guard
        # The EFFECTIVE on-box engine, read per resolution (TTL-cached by the caller's
        # ActiveEngine). While Flash-Next serves, every `local:*` route is remapped onto it;
        # while Standard serves, a Flash-Next pick falls back to the task's own route
        # (FLASH_NEXT_ENGINE_PLAN §4c). None -> no remap (tests).
        self._engine_loader = engine_loader
        # The cross-process local-admission gate (jbrain.llm.drain): a local call waits while
        # an engine switch drains, then RE-RESOLVES, because the engine may have changed under
        # it. None -> always open.
        self._admission_gate = admission_gate
        self._tasks = tasks
        # The disk layer for the agent-turn prefix (jbrain.llm.kv_prefix). The router is
        # where a turn is late enough to know its model and early enough to fix the cache:
        # between admission and dispatch, a lost prefix is restored in ~2 s instead of the
        # turn paying a ~60 s prefill. Optional; None keeps the prior behavior.
        self._kv_prefix = kv_prefix
        self._recorder = recorder
        # When local hosting is off, a stale stored `local:` override (saved while
        # it was on, then disabled) is ignored rather than routed at a dead
        # gateway — defense-in-depth behind the API's PUT guard. Defaults True so
        # test fakes behave as before.
        self._local_enabled = local_enabled
        # Capability-tier → (provider, model), and the set of tasks a human
        # explicitly pinned in config (an explicit pin outranks a prompt's tier).
        # Default to TIER_DEFAULTS so any router (including test fakes that pass
        # only tasks) can resolve a prompt's declared strength.
        self._tiers = dict(tiers) if tiers is not None else resolve_tiers({})
        self._pinned = pinned
        # The tiers an operator routed in config (JBRAIN_LLM_TIERS). A prompt's tier with no
        # such route is no route of its own, so its task follows `agent.turn`.
        self._pinned_tiers = pinned_tiers
        # The static route `resolve_tasks` gives a task nobody routed. A task still on it has no
        # route of its own and follows `agent.turn` (`_follows_primary`).
        self._default_route = (local_catalog.LOCAL_PROVIDER, default_model)
        # Where a picture-sending task goes instead of a chat model that cannot see
        # (`_followed_route`); None keeps such a task on its own static route.
        self._vision_model = vision_model
        # Loads the live DB-backed per-task overrides (spec + reasoning_effort).
        # None in tests/fakes → behaves exactly as the static config did.
        self._overrides_loader = overrides_loader
        # Loads the live per-model context-window overrides (catalog id → tokens)
        # so the meter reports the operator's chosen `-c`, not just the catalog
        # default. None → fall back to the catalog window.
        self._local_windows_loader = local_windows_loader
        # Residency admission: before a LOCAL completion the router calls ensure_room so
        # the memory budget evicts to hold the free-RAM floor. The gateway is configured
        # never to self-evict (llama_swap_config `swap: false`), so this is the ONLY thing
        # keeping a local load from co-loading past the unified-memory budget and
        # hard-locking the box — build_router REQUIRES one from its caller (it used to fall
        # back to a default that was quietly the weaker gate; c76288f deleted it), so there is
        # no unmanaged local path. None only on a bare test router with fake providers, which
        # never routes to `local`. ensure_room swallows its own
        # housekeeping hiccups, but the deliberate over-box refusal (ResidencyError, when a
        # model can't fit the box even after evicting everything) propagates and fails the
        # turn/job by design — better one failed call than an OOM hard-lock.
        self._residency = residency
        # Reads llama-server's `/slots` for the prefill fraction — how far a turn has got
        # through eating its prompt (jbrain.llm.prefill). Only the streamed path takes it, and
        # only on a local route; None everywhere else, where the watch starts no task.
        self._slots_probe = slots_probe

    async def _ensure_agent_prefix(
        self,
        task: str,
        provider: str,
        model: str,
        system: str,
        tools: Sequence[LlmTool],
        reasoning_effort: str | None,
        *,
        slot_role: SlotRole | None = None,
        conversation_key: str | None = None,
        slot: int | None = None,
    ) -> int | None:
        """Between admission and dispatch, put the agent-turn prefix back from disk if no
        slot holds it — ~2 s against the ~60 s prefill the turn would otherwise pay. Only
        the agent task, only a local model, always best-effort: any failure leaves the turn
        to prefill exactly as it would have without the store.

        On a pooled model the prefix goes into the slot the call was placed in, and a chat
        turn first gets its whole CONVERSATION back when one was saved (FLASH_NEXT F4c) —
        after which the persona alone is not restored over it. Returns the store's prepare
        sequence for the turn's note (None when the conversation layer did not run)."""
        if (
            self._kv_prefix is None
            or task != kv_prefix_mod.AGENT_TURN_TASK
            or provider != local_catalog.LOCAL_PROVIDER
        ):
            return None
        role = slot_roles.role_for(task, slot_role)
        seq: int | None = None
        pooled = local_catalog.slot_pool_of(model) is not None
        if pooled and slot is None:
            return None  # unpinned: no slot to restore into
        if kv_prefix_mod.chat_role(model, role) is not None:
            try:
                restored, seq = await self._kv_prefix.prepare_conversation(
                    model, conversation_key, system, tools, reasoning_effort, role=role, slot=slot
                )
                if restored:
                    return seq
            except Exception:  # noqa: BLE001 — the disk layer must never fail a turn
                log.warning("llm.kv_conversation_failed", model=model, exc_info=True)
        try:
            await self._kv_prefix.restore_if_lost(
                model,
                system,
                tools,
                reasoning_effort=reasoning_effort,
                role=role,
                slot=slot,
                for_turn=True,
            )
        except Exception:  # noqa: BLE001 — the disk layer must never fail a turn
            log.warning("llm.kv_restore_failed", model=model, exc_info=True)
        return seq

    def _note_agent_turn(
        self,
        task: str,
        provider: str,
        model: str,
        input_tokens: int,
        *,
        system: str = "",
        tools: Sequence[LlmTool] = (),
        reasoning_effort: str | None = None,
        slot_role: SlotRole | None = None,
        conversation_key: str | None = None,
        chat_key: str | None = None,
        output_tokens: int = 0,
        cached_tokens: int = 0,
        prepare_seq: int | None = None,
        tool_names: Sequence[str] = (),
        slot: int | None = None,
        learn: bool = True,
    ) -> None:
        """Tell the store a real turn's prompt size, so the slot that conversation grew keeps
        reading as 'prefix present' (restoring over it would wipe cached history to re-plant a
        prefix the conversation already extends).

        Named by IDENTITY, not just by task. `agent.turn` is not an interactive lane — the
        daily briefing, deep research and every spawned sub-agent run under it with a
        different system prompt and tool set — so passing the turn's own identity is what
        stops a background completion retiring a restore the owner's turn has not used."""
        if (
            self._kv_prefix is None
            or task != kv_prefix_mod.AGENT_TURN_TASK
            or provider != local_catalog.LOCAL_PROVIDER
        ):
            return
        fingerprint: str | None = None
        with contextlib.suppress(Exception):  # identity is best-effort; never fail a turn
            fingerprint = self._kv_prefix.identity_of(model, system, tools, reasoning_effort)
        role = slot_roles.role_for(task, slot_role)
        # Not the keeper's own primes (pinned to the slot it claimed): a prime is not a turn
        # that needed the prefix, and counting one would queue its prefix for a second prime.
        with contextlib.suppress(Exception):
            if learn:
                self._kv_prefix.note_prefix_seen(
                    model,
                    fingerprint,
                    system,
                    tools,
                    reasoning_effort,
                    role=role,
                    input_tokens=input_tokens,
                    cached_tokens=cached_tokens,
                )
        self._kv_prefix.note_agent_turn(
            model,
            input_tokens,
            fingerprint=fingerprint,
            role=role,
            chat_key=chat_key,
            cached_tokens=cached_tokens,
            slot=slot,
        )
        # An unpinned turn ran in whatever slot llama-server chose: no slot of the map can be
        # said to hold its conversation now.
        if slot is not None and kv_prefix_mod.chat_role(model, role) is not None:
            with contextlib.suppress(Exception):
                self._kv_prefix.note_conversation_turn(
                    model,
                    conversation_key,
                    fingerprint=fingerprint,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    cached_tokens=cached_tokens,
                    seq=prepare_seq,
                    tool_names=tool_names,
                    role=role,
                    slot=slot,
                )

    def _note_prefix_used(
        self,
        task: str,
        provider: str,
        model: str,
        system: str,
        tools: Sequence[LlmTool],
        reasoning_effort: str | None,
        *,
        slot_role: SlotRole | None = None,
        chat_key: str | None = None,
        slot: int | None = None,
    ) -> None:
        """Retire the store's restored-but-unused memo for a request that reached the model
        without completing — an abandoned stream — and drop any claim on the conversation
        its slot held, since what it holds now is unknown. Best-effort in every
        direction."""
        if (
            self._kv_prefix is None
            or task != kv_prefix_mod.AGENT_TURN_TASK
            or provider != local_catalog.LOCAL_PROVIDER
        ):
            return
        role = slot_roles.role_for(task, slot_role)
        with contextlib.suppress(Exception):
            if kv_prefix_mod.chat_role(model, role) is not None and slot is not None:
                self._kv_prefix.note_conversation_abandoned(model, chat_key, role=role, slot=slot)
            fingerprint = self._kv_prefix.identity_of(model, system, tools, reasoning_effort)
            self._kv_prefix.note_prefix_used(model, fingerprint, role=role, slot=slot)

    async def _place(
        self,
        task: str,
        provider: str,
        model: str,
        slot_role: SlotRole | None,
        key: str | None,
        exact_slot: int | None,
    ) -> tuple[int | None, bool]:
        """(the slot this call runs in, whether it was placed — and so must be released). On
        a pooled local model the slot map places the call by role and conversation key
        (`SlotMap.place`: the slot holding `key`'s conversation, else the role's warm slot, a
        free one, or the oldest idle conversation); the claim keeps a re-warm or another
        placement off it until `_release` when the call ends. `exact_slot` (the keeper priming
        a slot it claimed itself) skips placement. Anything else, or a placer that fails, runs
        unpinned. Every slot busy past the wait raises `KvPoolBusyError`."""
        if provider != local_catalog.LOCAL_PROVIDER or local_catalog.slot_pool_of(model) is None:
            return None, False
        if exact_slot is not None:
            return exact_slot, False
        if self._placer is None:
            return None, False
        role = slot_roles.role_for(task, slot_role)
        # The owner is watching the interactive turn; it gives up on a full pool far sooner
        # than a background job, which the worker defers and retries anyway.
        wait_s = (
            kv_pool_guard_mod.INTERACTIVE_WAIT_S
            if role is SlotRole.INTERACTIVE
            else kv_pool_guard_mod.DEFAULT_WAIT_S
        )
        try:
            slot = await self._placer.place(model, role, key, wait_s=wait_s)
        except kv_pool_guard_mod.KvPoolBusyError:
            raise
        except Exception:  # noqa: BLE001 — placement is a cache choice, never a failed turn
            log.warning("llm.slot_place_failed", model=model, exc_info=True)
            return None, False
        return slot, slot is not None

    async def _release(self, model: str, slot: int | None, placed: bool) -> None:
        """A placed call ended, however it ended: its claim on the slot goes."""
        if not placed or slot is None or self._placer is None:
            return
        with contextlib.suppress(Exception):
            await self._placer.release(model, slot)

    def _check_exact_slot(
        self, provider: str, model: str, slot: int | None, exact_slot: int | None
    ) -> None:
        """Right before an exact-slot prime is sent: refuse it if a call was placed in the slot
        while it waited, or jerv's chat stopped being quiet (`ChatSlotTakenError`) — the prime
        would overwrite a live conversation or slow the owner's turn."""
        if (
            exact_slot is None
            or self._kv_prefix is None
            or provider != local_catalog.LOCAL_PROVIDER
            or self._kv_prefix.prime_target_free(model, slot)
        ):
            return
        raise kv_prefix_mod.ChatSlotTakenError(
            f"{model}'s slot {slot} was taken by a call; the prime is not sent"
        )

    async def _admit_local(self, provider: str, model: str) -> str:
        """Admit a local model; the served name residency actually admitted (it differs only
        when the engine changed under the call — a remap). None from a fake means "as asked"."""
        if provider == local_catalog.LOCAL_PROVIDER and self._residency is not None:
            return await self._residency.ensure_room(model) or model
        return model

    async def _admitted(
        self,
        task: str,
        strength: str | None,
        spec_override: str | None,
        resolved: tuple[str, str, str | None],
    ) -> tuple[str, str, str | None]:
        """Admit the resolved route and return the one to SEND. When residency admitted a
        different model than the router resolved (the engine switched between the two reads),
        resolve again — the route now sees the same engine — and if the two still disagree, send
        the admitted name with the effort re-gated on it. Never send one name and admit another."""
        provider, model, effort = resolved
        admitted = await self._admit_local(provider, model)
        if admitted == model:
            return resolved
        again = await self._resolve_live(task, strength, spec_override)
        if again[:2] == (provider, admitted):
            return again
        return provider, admitted, effort if _reasoning_capable(provider, admitted) else None

    async def admit_local_load(self, served_model: str) -> str:
        """Make room for a local model a CALLER is about to load itself, through the same
        admission a routed completion gets.

        For the warm keeper, which must bring weights up before it can restore a saved KV slot
        (a cold model has no slots to restore into) and so cannot let the priming completion be
        what loads it. Without this it would either skip admission — co-loading past the
        unified-memory budget, on a box that hard-locks when that happens — or reach into
        `_admit_local`, which is the same bypass with extra steps. Returns the served name
        admitted, which is the one to load."""
        return await self._admit_local(local_catalog.LOCAL_PROVIDER, served_model)

    def _resolve(self, task: str, strength: str | None) -> tuple[str, str]:
        """Precedence: an explicit per-task pin (JBRAIN_LLM_TASKS) wins; else the
        prompt's capability tier (`strength`) when an operator routed that tier
        (JBRAIN_LLM_TIERS); else the task default. So a prompt selects model strength by
        declaring a tier, while an operator can still override a single task to a specific
        model. An unrouted tier is the same box default as every task, so it does not
        displace the task's own route."""
        if task in self._pinned:
            return self._tasks[task]
        if strength is not None:
            if strength not in self._tiers:
                raise LlmError(f"unknown LLM strength tier: {strength!r}")
            if strength in self._pinned_tiers:
                return self._tiers[strength]
        try:
            return self._tasks[task]
        except KeyError:
            raise LlmError(f"unknown LLM task: {task!r}") from None

    async def primary_local_served_model(self) -> str | None:
        """The served-model name `agent.turn` resolves to WHEN it routes local — folding in
        the live DB override, the env pin/default, and the local-hosting gate — else None
        (local hosting off). The WarmKeeper reads this to decide which model
        to keep resident+primed, so it tracks a re-route the same way a real turn does. Never
        raises: a bad override degrades to the static route, exactly as a real call would."""
        if not self._local_enabled:
            return None
        overrides: Mapping[str, Mapping[str, str]] = {}
        if self._overrides_loader is not None:
            try:
                overrides = await self._overrides_loader()
            except Exception:  # noqa: BLE001 — a settings read hiccup must not wedge the keeper
                overrides = {}
        provider, model = self._followed_primary_model(overrides)
        provider, model = await self._on_engine(_PRIMARY_MODEL_TASK, None, provider, model)
        return model if provider == local_catalog.LOCAL_PROVIDER else None

    async def active_engine(self) -> engines.Engine | None:
        """The effective on-box engine, or None when this router was built without a loader."""
        return await self._active_engine()

    async def _active_engine(self) -> engines.Engine | None:
        if self._engine_loader is None:
            return None
        try:
            return await self._engine_loader()
        except Exception:  # noqa: BLE001 — a settings hiccup reads as the engine every box runs
            return engines.DEFAULT_ENGINE

    async def _on_engine(
        self, task: str, strength: str | None, provider: str, model: str
    ) -> tuple[str, str]:
        """The (provider, model) a resolved route actually runs on with the active engine.

        A local route of the other engine is remapped onto the active engine's sole model
        (Flash-Next on: everything local goes to it). When the active engine has no sole model
        (Standard on, Flash-Next picked) the task falls back to its STATIC route — env pin,
        tier or default — never refused. Stored picks are untouched; this is per call."""
        if provider != local_catalog.LOCAL_PROVIDER:
            return provider, model
        active = await self._active_engine()
        if active is None:
            return provider, model
        mapped = local_catalog.remap_for_engine(model, active)
        if mapped is not None:
            return provider, mapped
        fallback_provider, fallback_model = self._resolve(task, strength)
        if fallback_provider != local_catalog.LOCAL_PROVIDER:
            return fallback_provider, fallback_model
        fallback_mapped = local_catalog.remap_for_engine(fallback_model, active)
        # Even the static route is the other engine's: leave it, and residency refuses it with
        # the "switch engines" sentence rather than this guessing a model.
        return provider, fallback_mapped or model

    def _follows_primary(self, task: str, strength: str | None) -> bool:
        """Whether `task` has no static route of its own — still on the box default, with no
        env pin and no configured tier for the prompt's `strength` — and so runs where
        `agent.turn` runs. Every model is on the box, and the one the operator picked for the
        chat is the one the WarmKeeper holds warm: a task that names none must not load a
        second model beside it. Unlike the `_FOLLOW_PRIMARY_MODEL` titles, a stored pick of the
        task's own still wins over this."""
        return (
            task != _PRIMARY_MODEL_TASK
            and task not in self._pinned
            and self._tasks.get(task) == self._default_route
            and (strength is None or strength not in self._pinned_tiers)
            and _PRIMARY_MODEL_TASK in self._tasks
        )

    def _followed_primary_model(
        self, overrides: Mapping[str, Mapping[str, str]]
    ) -> tuple[str, str]:
        """The (provider, model) `agent.turn` resolves to from PERSISTENT config — its env
        pin/default plus a stored DB override, but NOT a per-call `spec_override` (a title is a
        background job with no per-conversation model pick). This is the route the title tasks
        follow. A malformed or can't-serve-local `agent.turn` override degrades to its static
        route, exactly as a direct call to `agent.turn` would, so a title never breaks."""
        provider, model = self._resolve(_PRIMARY_MODEL_TASK, None)
        spec = (overrides.get(_PRIMARY_MODEL_TASK) or {}).get("spec")
        if spec is not None:
            try:
                sp, sm = _split_spec(_PRIMARY_MODEL_TASK, spec)
            except LlmError:
                log.warning("llm.override_bad_spec", task=_PRIMARY_MODEL_TASK, spec=spec)
            else:
                if sp == "local" and not self._local_enabled:
                    log.warning("llm.local_override_ignored", task=_PRIMARY_MODEL_TASK, spec=spec)
                else:
                    provider, model = sp, sm
        return provider, model

    def _followed_route(
        self,
        task: str,
        strength: str | None,
        static: tuple[str, str],
        overrides: Mapping[str, Mapping[str, str]],
    ) -> tuple[str, str]:
        """The route a following task takes: `agent.turn`'s, unless the task sends images
        (a vision task, or a `vision`-strength prompt) and that model cannot see them, whose
        missing projector would fail every image call. Then the box's vision model
        (`box_vision_model`), else the task's own `static` route (`follow_spec` is the
        screen's twin)."""
        provider, model = self._followed_primary_model(overrides)
        sends_images = is_vision_task(task) or strength == "vision"
        if (
            sends_images
            and provider == local_catalog.LOCAL_PROVIDER
            and not local_catalog.supports_vision(model)
        ):
            if self._vision_model is not None:
                return local_catalog.LOCAL_PROVIDER, self._vision_model
            return static
        return provider, model

    async def _resolve_live(
        self, task: str, strength: str | None, spec_override: str | None = None
    ) -> tuple[str, str, str | None]:
        """Resolve (provider, model, reasoning_effort) folding in the live DB
        overrides. A stored `spec` is the HIGHEST-precedence PERSISTENT selector —
        above an env pin, the strength tier, and the task default — because the
        settings screen is the operator's live control surface and must win over any
        deploy-time config. A stored `reasoning_effort` applies only when the
        resolved model is reasoning-capable (a local reasoning model like
        gpt-oss/GLM); for anything else it is dropped. Malformed stored
        entries are ignored: a bad saved setting must never break a call.

        `spec_override` is a per-CALL selector (the omnibox's per-conversation agent
        model pick) that outranks even the stored spec — it is the caller saying
        "run THIS turn on that model". Same guards as the stored spec: a malformed or
        can't-serve-local override is ignored (the call falls back to the resolved
        route) rather than breaking the turn. When it lands, the reasoning effort is
        re-gated on the overridden model, so picking a non-reasoning local model
        drops the effort param the resolved route would have carried.

        Effort precedence, lowest first: the task's bucket default, a stored Standard
        effort, then — only when the route lands on a non-Standard engine's model after the
        remap — the owner's per-engine level for the task, else its tier
        (`_engine_effort`). A per-call `effort_override` is applied by the callers on top of
        all of these (`converse`, `converse_stream`, `effective_reasoning_effort`)."""
        provider, model = self._resolve(task, strength)
        # The task's bucket default (high/low deviations only) unless a stored
        # override replaces it below — so a fresh box runs at the right effort.
        reasoning_effort: str | None = TASK_REASONING_DEFAULTS.get(task)
        overrides: Mapping[str, Mapping[str, str]] = {}
        if self._overrides_loader is not None:
            overrides = await self._overrides_loader()
        # A title follows the primary chat model (agent.turn) rather than its own default, so
        # re-routing agent.turn moves the titles with it and no title needs separate config. A
        # prompt tier (strength) or an env pin on the title opts out; an explicit per-task pin
        # below still wins over the follow. Skipped when agent.turn isn't a configured task
        # (a minimal/test router), so the title just keeps its own route.
        followed = (
            task in _FOLLOW_PRIMARY_MODEL
            and strength is None
            and task not in self._pinned
            and _PRIMARY_MODEL_TASK in self._tasks
        )
        if followed or self._follows_primary(task, strength):
            provider, model = self._followed_route(task, strength, (provider, model), overrides)
        entry = overrides.get(task) or {}
        spec = entry.get("spec")
        # A follow task (a title) ALWAYS tracks agent.turn — a stored own-task spec (a stale
        # pin from before the title tasks left the picker, or one set via a direct PUT) must
        # NOT redirect it to a separate model, which would reintroduce the very "title swaps
        # in a different model" problem this follow exists to prevent. So the own-task spec
        # (and stored effort) are ignored while following; the per-call spec_override (the
        # chat's own model) still wins below.
        if spec is not None and not followed:
            try:
                sp, sm = _split_spec(task, spec)
            except LlmError:
                log.warning("llm.override_bad_spec", task=task, spec=spec)
            else:
                # Ignore a local override the operator can no longer serve.
                if sp == "local" and not self._local_enabled:
                    log.warning("llm.local_override_ignored", task=task, spec=spec)
                else:
                    provider, model = sp, sm
        stored_effort = entry.get("reasoning_effort")
        if stored_effort and not followed:
            reasoning_effort = stored_effort
        if spec_override is not None:
            try:
                sp, sm = _split_spec(task, spec_override)
            except LlmError:
                log.warning("llm.call_override_bad_spec", task=task, spec=spec_override)
            else:
                if sp == "local" and not self._local_enabled:
                    log.warning("llm.local_call_override_ignored", task=task, spec=spec_override)
                else:
                    provider, model = sp, sm
        # After every selector, so a stored pick, an env pin and a per-call override are all
        # remapped alike, and BEFORE the effort gate, so the effort is judged on the model
        # that will actually run (Flash-Next reasons; a remapped vision model did not).
        provider, model = await self._on_engine(task, strength, provider, model)
        if provider == local_catalog.LOCAL_PROVIDER:
            reasoning_effort = await self._engine_effort(task, model, reasoning_effort)
        if not _reasoning_capable(provider, model):
            reasoning_effort = None
        return provider, model, reasoning_effort

    async def _engine_effort(self, task: str, model: str, effort: str | None) -> str | None:
        """`effort`, replaced by the owner's level for `task` on the engine `model` runs on —
        the task's own row, else its tier's (jbrain.llm.engine_effort). Keyed off the model that
        will run, AFTER the remap, so a stored Standard pick, an env pin, a tier and a per-call
        `spec_override` that all land on Flash-Next get Flash-Next's level alike. A Standard
        model never reads the table, so Standard routing is exactly what it was; a failed read
        keeps `effort` rather than failing the call."""
        if self._engine_efforts_loader is None:
            return effort
        engine = local_catalog.engine_of(model)
        if engine == engines.STANDARD:
            return effort
        try:
            efforts = await self._engine_efforts_loader()
        except Exception:  # noqa: BLE001 — EngineEffortCache never raises; a bare loader might
            return effort
        level, _scope = efforts.resolve(engine, task, task_tier(task))
        return level if level is not None else effort

    async def _replay_on(self, provider: str, model: str) -> bool:
        """The owner's toggle for showing `model` its own earlier thinking, on the engine it runs
        on (`EngineEfforts.replays`). On by default, and on when there is no loader or the read
        fails, the same as a box that never set it; `_fit_replay` still applies the catalog's
        template gate, so this alone never puts thinking on a wire that cannot take it."""
        if provider != local_catalog.LOCAL_PROVIDER or self._engine_efforts_loader is None:
            return True
        engine = local_catalog.engine_of(model)
        if engine == engines.STANDARD:
            return True
        try:
            efforts = await self._engine_efforts_loader()
        except Exception:  # noqa: BLE001 — EngineEffortCache never raises; a bare loader might
            return True
        return efforts.replays(engine)

    async def _route(
        self, task: str, strength: str | None, spec_override: str | None
    ) -> tuple[str, str, str | None]:
        """`_resolve_live`, held at the local-admission gate. A local call that had to wait
        for an engine switch resolves again: the engine it resolved against may be gone."""
        resolved = await self._resolve_live(task, strength, spec_override)
        gate = self._admission_gate
        if resolved[0] == local_catalog.LOCAL_PROVIDER and gate is not None and await gate():
            resolved = await self._resolve_live(task, strength, spec_override)
        return resolved

    async def context_window(
        self,
        task: str,
        strength: str | None = None,
        spec_override: str | None = None,
        slot_role: SlotRole | None = None,
    ) -> int:
        """The total context window (tokens) the `task` will actually run against
        after live overrides — the denominator for the PWA's context-usage meter. A
        local model's window comes from the catalog (the gateway's `-c`), or the owner's
        stored per-model override of it.
        `spec_override` (the per-conversation model pick) makes the window reflect
        the model the turn will actually run on, not the resolved default."""
        _provider, model, _ = await self._resolve_live(task, strength, spec_override)
        pool = local_catalog.pool_of(model)
        if pool is not None:
            # A pooled model's window is the call's slot cap, whatever a stored `-c`
            # override says — one saved before the pool existed would overstate it.
            return pool.cap(slot_roles.role_for(task, slot_role))
        if self._local_windows_loader is not None:
            windows = await self._local_windows_loader()
            cat_id = local_catalog.id_for_served(model)
            if cat_id is not None and cat_id in windows:
                return windows[cat_id]
        return local_catalog.context_window(model)

    async def supports_vision(
        self, task: str, strength: str | None = None, spec_override: str | None = None
    ) -> bool:
        """Whether the model `task` actually resolves to (after live overrides) can accept image
        content in a turn. A model declares it in the catalog — a text-only gateway model like
        gpt-oss has no vision projector. The agent path consults this to DROP image bytes a
        non-vision model can't read (the model still sees the attachment's id as text, so it can
        edit it or analyze it by reference). `spec_override` (the per-conversation pick) makes the
        check reflect the turn's actual model."""
        _provider, model, _ = await self._resolve_live(task, strength, spec_override)
        return local_catalog.supports_vision(model)

    async def supports_video(
        self, task: str, strength: str | None = None, spec_override: str | None = None
    ) -> bool:
        """Whether the model `task` resolves to (after live overrides and the engine remap)
        takes a native video part. Keyed on the catalog flag, never on `provider == "local"`:
        the Standard engine is local too and has no video path (NATIVE_VIDEO_PLAN V1)."""
        provider, model, _ = await self._resolve_live(task, strength, spec_override)
        return provider == local_catalog.LOCAL_PROVIDER and local_catalog.supports_video(model)

    async def watches_video(
        self, task: str, strength: str | None = None, spec_override: str | None = None
    ) -> bool:
        """Whether the model `task` resolves to is offered `watch_video`: one that takes a
        clip, or a picture-only one whose catalog entry watches a span as pictures."""
        provider, model, _ = await self._resolve_live(task, strength, spec_override)
        return provider == local_catalog.LOCAL_PROVIDER and local_catalog.watches_video(model)

    async def effective_reasoning_effort(
        self,
        task: str,
        strength: str | None = None,
        spec_override: str | None = None,
        effort_override: str | None = None,
    ) -> str | None:
        """The reasoning effort a `task` will actually run with after live overrides —
        None when the resolved model isn't reasoning-capable. Lets a caller (e.g. the
        agent loop) size its budget to how hard the model is set to think.
        `spec_override` (the per-conversation pick) re-gates the effort on the
        overridden model, so a turn steered onto a non-reasoning local model reports
        None rather than the resolved route's effort. `effort_override` (the pick's
        reasoning level) wins over the stored effort and any per-engine level under the
        same capability gate — matching what `converse`/`converse_stream` will actually
        send."""
        provider, model, effort = await self._resolve_live(task, strength, spec_override)
        if effort_override is not None and _reasoning_capable(provider, model):
            return effort_override
        return effort

    def spec(self, task: str, strength: str | None = None) -> tuple[str, str]:
        """The (provider, model) a task resolves to from STATIC config alone — env
        pin, prompt tier, or task default. It does NOT see the live DB overrides, so
        it must not stamp provenance for an operator-overridable task; use it only
        where the live route can't matter (e.g. a routability probe). Pass the
        prompt's `strength` so a tier resolves the way `complete` would."""
        return self._resolve(task, strength)

    async def effective_spec(
        self, task: str, strength: str | None = None, spec_override: str | None = None
    ) -> tuple[str, str]:
        """The (provider, model) a task will ACTUALLY run on after folding in the live
        DB overrides — the override-aware sibling of `spec()`. Provenance stamps
        (`extractor`, an extract's `tool`) MUST use this so the recorded model matches
        the one `complete` used; `spec()` would mis-stamp the static default for any
        task the operator re-routed in Settings. `spec_override` (the per-conversation
        model pick) reports the model the turn actually runs on, matching what its
        sibling resolvers here already do — without it, a turn steered onto another
        model would be stamped with the default route's name."""
        return (await self._resolve_live(task, strength, spec_override))[:2]

    @staticmethod
    def _toks_per_s(output_tokens: int, elapsed_s: float) -> float | None:
        """End-to-end output tokens/sec (prefill included) — the throughput a caller
        actually feels, which is why a bandwidth-bound local model (a dense one, or a
        big-active-param MoE) reads low. None for a zero/negative interval. Logged per
        call so 'ask vs response time and t/s' is visible in the api log without
        llama-server's own timings (llama-swap doesn't surface those)."""
        return round(output_tokens / elapsed_s, 1) if elapsed_s > 0 else None

    @staticmethod
    def _resolve_sampling(
        provider: str, model: str, reasoning_effort: str | None, override: Sampling | None
    ) -> Sampling:
        """The sampling a call actually runs with: the resolved model's recommended
        defaults (jbrain.llm.model_sampling) with the caller's per-task `.prompt`
        override merged on top. Applied to EVERY call, so a model runs at its card's
        values even when no override is given — the fix for the whole-catalog gap."""
        return model_sampling.default_sampling(provider, model, reasoning_effort).merge(override)

    async def _record(self, task: str, provider: str, model: str, usage: LlmUsage) -> None:
        if self._recorder is None:
            return
        try:
            await self._recorder.record(task=task, provider=provider, model=model, usage=usage)
        except Exception as exc:  # noqa: BLE001 - accounting must never fail or slow a call
            log.warning("llm.usage_record_failed", task=task, error=repr(exc))

    @staticmethod
    def _tracked(
        task: str, provider: str, model: str
    ) -> contextlib.AbstractAsyncContextManager[model_calls.Call]:
        """Open this call's row on the vitals page (jbrain.model_calls) for as long as it
        holds its slot. Entered inside the slot pin, so a call queued behind another is not
        listed as running before it is."""
        caller, label = model_calls.router_caller(task)
        return model_calls.track(
            caller,
            label,
            model=model,
            task=task,
            local=provider == local_catalog.LOCAL_PROVIDER,
        )

    @contextlib.asynccontextmanager
    async def _narrated(
        self,
        task: str,
        provider: str,
        model: str,
        *,
        id_slot: int | None,
        prompt_chars: int,
        detail: str | None,
    ) -> AsyncIterator[_Live]:
        """Narrate one call the same way whichever entry point made it: its vitals row, and
        the box's prefill row while the model reads. Entered inside the slot pin, so a call
        queued behind another is not listed as running before it is.

        The gap before the first part is PREFILL, the longest silence a local call has.
        `watch` publishes how far in it is while the gap runs and stops the moment anything
        streams. The row is opened by the first fraction that shows a wait, so a call that
        answers off a primed prefix, which is most of them, writes nothing at all. `detail`
        names what is being read.

        `detail=None` is a call nobody is watching (`complete`, a whole-answer `converse`):
        it gets its vitals row but no prefill row. That row feeds the chat's status line,
        which would otherwise say "Reading your prompt…" over the owner's own turn for a
        wiki rewrite the worker happened to be reading."""
        probe = self._slots_probe if provider == local_catalog.LOCAL_PROVIDER else None
        # An engine that hands out its own sessions reports each call's prefill in that call's
        # stream (`PromptProgress`); its `/slots` could only offer the first busy one, which
        # with helpers running is as likely someone else's.
        reports = probe is not None and not local_catalog.pins_slots(model)
        if detail is None:
            async with self._tracked(task, provider, model) as call:
                live = _Live(
                    call,
                    _nothing_to_settle,
                    lambda: None,
                    _prompt_reader(probe, model, id_slot, call),
                )
                try:
                    yield live
                finally:
                    live.close()
            return
        async with (
            self._tracked(task, provider, model) as call,
            # The run's ref rides on the row so a chat reads only its own prefill: a scheduled
            # task's "what gmail_search returned" once showed over the owner's open chat.
            box_events.lazy_span(
                box_events.PREFILL, model, detail=detail, ref=model_calls.current().ref
            ) as (
                publish,
                prefill_done,
            ),
            prefill.watch(
                None if reports else probe,
                model,
                prompt_chars=prompt_chars,
                on_progress=publish if probe is not None else None,
                slot_id=id_slot,
            ) as stop_watch,
        ):
            live = _Live(
                call,
                prefill_done,
                stop_watch,
                _prompt_reader(probe, model, id_slot, call),
                prefill.StreamedPrefill(publish, asyncio.get_running_loop().time)
                if reports
                else None,
            )
            try:
                yield live
            finally:
                live.close()
                await live.settle()

    @contextlib.asynccontextmanager
    async def _slot_pin(
        self,
        task: str,
        slot_role: SlotRole | None,
        provider: str,
        model: str,
        *,
        chars: int,
        n_images: int,
        max_tokens: int,
        video_tokens: int = 0,
        slot: int | None = None,
        fill_slot: bool = False,
        owner_watching: bool = False,
        watch: _PinWatch | None = None,
    ) -> AsyncIterator[tuple[int | None, int]]:
        """The slot to pin and the output budget to send, held for the duration of the call.

        Only a pooled local model is pinned, in the slot it was placed in. Its call is admitted
        against its role's cap first — `SlotCapError` before anything is sent, or the output
        clamped — then the pool guard makes room for it and checks the live layout (unpinned
        on a mismatch, or when no slot was placed).

        `fill_slot` lets a placed interactive call (or any call the owner is watching,
        `owner_watching`) generate up to the room its role's cap leaves beyond the prompt, never
        below `max_tokens`; the pool guard books only a rolling
        `BOOKED_OUTPUT_TOKENS` of it, so the larger stop point does not crowd the pool. `watch`
        is filled with the prompt estimate and the guard's out-of-room check for that call."""
        pool = local_catalog.pool_of(model) if provider == local_catalog.LOCAL_PROVIDER else None
        if pool is None:
            yield None, max_tokens
            return
        role = slot_roles.role_for(task, slot_role)
        prompt_tokens = slot_roles.estimate_prompt_tokens(
            model, chars=chars, n_images=n_images, video_tokens=video_tokens
        )
        base = max_tokens
        # The owner's chat alone may run to its slot's room: a background step has no one watching
        # to press Stop, and a fixed cap only cut a long think off with no answer. A plan step
        # the owner has open is watched too (`owner_watching`), though it runs in the scheduled
        # slot: the base cap cut one off inside a 16k-token tool call (2026-12-17). On
        # llama-server only through the guard, which tends a placed call's room as it grows: a
        # busy request that outruns the pool fails every request in it. Gufo backs a session's
        # K/V page by page and reclaims idle sessions itself, so it needs no tender; it had kept
        # the base stop point, which cut a Research turn off mid-think (2026-12-19). No ceiling
        # under the slot's room: a 32k one meant only for runaways cut real work off, and the loop
        # watch (`llm/repetition.py`) and Stop are what end a runaway (owner, 2026-12-19).
        pinned = local_catalog.pins_slots(model)
        if (
            fill_slot
            and (role is SlotRole.INTERACTIVE or owner_watching)
            and (self._pool_guard is not None or not pinned)
        ):
            max_tokens = max(max_tokens, pool.cap(role) - prompt_tokens)
        if self._pool_guard is None or not pinned:
            # No guard (a process without one), or an engine whose sessions float (Gufo): the
            # role's cap still holds, but there is no slot to tend, erase or pin.
            admission = slot_roles.admit(
                pool, role, prompt_tokens=prompt_tokens, max_tokens=max_tokens
            )
            yield slot, admission.max_tokens
            return
        # The owner is watching the interactive turn; it gives up on a full pool far sooner
        # than a background job, which the worker defers and retries anyway.
        wait_s = kv_pool_guard_mod.INTERACTIVE_WAIT_S if role is SlotRole.INTERACTIVE else None
        guard = self._pool_guard
        async with guard.placed(
            model,
            pool,
            role,
            slot=slot,
            prompt_tokens=prompt_tokens,
            max_tokens=max_tokens,
            wait_s=wait_s,
        ) as placement:
            if watch is not None:
                watch.prompt_tokens = prompt_tokens
                watch.out_of_room = lambda: guard.out_of_room(placement)
            # An unpinned call has no tender behind it, so it keeps the base stop point.
            sent = (
                placement.max_tokens
                if placement.slot is not None
                else min(placement.max_tokens, base)
            )
            yield placement.slot, sent

    @staticmethod
    def _fit_replay(
        task: str,
        slot_role: SlotRole | None,
        provider: str,
        model: str,
        *,
        system: str,
        messages: Sequence[LlmMessage],
        tools: Sequence[LlmTool],
        n_images: int,
        max_tokens: int,
        video_tokens: int = 0,
        owner_on: bool = True,
    ) -> tuple[bool, int, int]:
        """(replay?, prompt chars to book, estimated replayed tokens) for one tool-aware turn.

        Replays every step's reasoning to a model that preserves it, while the owner has the
        engine's toggle on (`owner_on`, `_replay_on`) — unless that is what would push the
        prompt past its role's slot cap. Then the turn runs WITHOUT the replay rather than
        failing: the thinking is an aid to consistency, the turn is the thing the owner asked
        for. That round's prompt then diverges from the last one at its first replayed step and
        re-reads from there — the price of not overflowing, paid only at the cap. Only the cap
        is checked here (pure, nothing is reserved); the pin that follows books whichever size
        was chosen."""
        bare = slot_roles.prompt_chars(system, messages, tools)
        if not owner_on or not local_catalog.replays_reasoning(provider, model):
            return False, bare, 0
        chars = slot_roles.prompt_chars(system, messages, tools, replay_model=model)
        if chars == bare:
            return False, bare, 0
        pool = local_catalog.pool_of(model)
        if pool is not None:
            role = slot_roles.role_for(task, slot_role)
            prompt_tokens = slot_roles.estimate_prompt_tokens(
                model, chars=chars, n_images=n_images, video_tokens=video_tokens
            )
            try:
                slot_roles.admit(pool, role, prompt_tokens=prompt_tokens, max_tokens=max_tokens)
            except slot_roles.SlotCapError:
                log.info("llm.reasoning_replay_dropped", task=task, model=model, chars=chars)
                return False, bare, 0
        return True, chars, round(prefill.estimate_tokens(model, chars - bare))

    @staticmethod
    def _calibrate(provider: str, model: str, chars: int, n_images: int, usage: LlmUsage) -> None:
        # Every local call's real prompt size tightens the estimate the slot caps are checked
        # with. An image's tokens have no characters behind them, and on a short prompt the
        # chat template's fixed overhead dominates the ratio, so those calls are skipped.
        # This applies on the Standard engine too, where only streamed turns calibrated before
        # F3b: the same ratio drives its prefill bar, and more real samples only sharpen it.
        if (
            provider == local_catalog.LOCAL_PROVIDER
            and n_images == 0
            and usage.input_tokens >= _MIN_CALIBRATION_TOKENS
        ):
            prefill.calibrate(model, chars, usage.input_tokens)

    async def complete(
        self,
        task: str,
        *,
        system: str,
        user_text: str,
        images: Sequence[LlmImage] = (),
        videos: Sequence[LlmVideo] = (),
        json_schema: dict[str, Any] | None = None,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        strength: str | None = None,
        spec_override: str | None = None,
        sampling: Sampling | None = None,
        slot_role: SlotRole | None = None,
        local_only: bool = False,
        effort_override: str | None = None,
    ) -> LlmResult:
        # `spec_override` is the per-call model pick (the omnibox's per-conversation
        # agent model) — same precedence as in converse_stream, so a background
        # completion (e.g. the research-report titler) can run on the exact model the chat
        # turn will use, no separate route and no model swap. `effort_override` is
        # `converse`'s: a caller whose tight budget has no room for thinking sends "none".
        provider, model, reasoning_effort = await self._admitted(
            task, strength, spec_override, await self._route(task, strength, spec_override)
        )
        if effort_override is not None and _reasoning_capable(provider, model):
            reasoning_effort = effort_override
        # Checked on the route actually sent, after admission: a caller holding firewalled
        # text (the tool-use review) checked the route once, but an engine switch or a moved
        # agent.turn between that check and this call can re-resolve it off the box.
        if local_only and provider != local_catalog.LOCAL_PROVIDER:
            raise LlmError(f"{task} is local-only and resolved to {provider}:{model}")
        # `sampling` is the prompt's per-task override (its `.prompt` `config: sampling:`
        # block); it merges over the resolved model's recommended defaults.
        resolved_sampling = self._resolve_sampling(provider, model, reasoning_effort, sampling)
        client = self._clients[provider]
        chars = len(system) + len(user_text)
        start = time.perf_counter()
        slot, placed = await self._place(task, provider, model, slot_role, None, None)
        try:
            result = await self._complete_in_slot(
                task,
                provider,
                model,
                reasoning_effort,
                resolved_sampling,
                client,
                slot=slot,
                slot_role=slot_role,
                system=system,
                user_text=user_text,
                images=images,
                videos=videos,
                json_schema=json_schema,
                max_tokens=max_tokens,
                chars=chars,
            )
        finally:
            await self._release(model, slot, placed)
        elapsed = time.perf_counter() - start
        log.info(
            "llm.complete",
            task=task,
            provider=provider,
            model=model,
            input_tokens=result.usage.input_tokens,
            output_tokens=result.usage.output_tokens,
            # A one-shot that spent its budget on a hidden thinking trace shows up as
            # empty text + large reasoning_chars — the signature of a starved budget.
            reasoning_chars=len(result.reasoning),
            elapsed_ms=round(elapsed * 1000),
            output_tokens_per_s=self._toks_per_s(result.usage.output_tokens, elapsed),
        )
        return result

    async def _complete_in_slot(
        self,
        task: str,
        provider: str,
        model: str,
        reasoning_effort: str | None,
        resolved_sampling: Sampling | None,
        client: LlmClient,
        *,
        slot: int | None,
        slot_role: SlotRole | None,
        system: str,
        user_text: str,
        images: Sequence[LlmImage],
        videos: Sequence[LlmVideo],
        json_schema: dict[str, Any] | None,
        max_tokens: int,
        chars: int,
    ) -> LlmResult:
        """`complete` once its route and slot are chosen."""

        def capture() -> contextlib.AbstractContextManager[None]:
            return self._capture.scoped(
                slot_roles.role_for(task, slot_role),
                provider,
                model,
                system=system,
                json_schema=json_schema,
                reasoning_effort=reasoning_effort,
            )

        async with (
            self._slot_pin(
                task,
                slot_role,
                provider,
                model,
                chars=chars,
                n_images=len(images),
                max_tokens=max_tokens,
                video_tokens=sum(slot_roles.video_tokens_charge(v.seconds) for v in videos),
                slot=slot,
            ) as (id_slot, max_tokens),
            self._narrated(
                task, provider, model, id_slot=id_slot, prompt_chars=chars, detail=None
            ) as live,
        ):
            call = live.call
            # Only when pinned: test fakes and older clients do not take the keyword.
            slot_kw: dict[str, Any] = {} if id_slot is None else {"id_slot": id_slot}
            # Only when sent, for the same reason: no existing fake takes `videos`.
            if videos:
                slot_kw["videos"] = videos
            with live_parts.listening(live.part), capture():
                result = await client.complete(
                    model=model,
                    system=system,
                    user_text=user_text,
                    images=images,
                    json_schema=json_schema,
                    max_tokens=max_tokens,
                    reasoning_effort=reasoning_effort,
                    sampling=resolved_sampling,
                    **slot_kw,
                )
            # A video's frames are image tokens with no characters behind them. A call cut on a
            # loop carries guessed usage, which must not calibrate.
            if result.stop_reason != "repetition":
                self._calibrate(provider, model, chars, len(images) + len(videos), result.usage)
            # Recorded per provider call (the re-ask spends tokens too): the
            # ledger tracks what was billed, not what was usable.
            await self._record(task, provider, model, result.usage)
            _report(call, result.usage)
            # A one-shot cut on a loop is asked once more like a bad JSON answer, and refused
            # if it loops again: its text is the loop, and no caller should store that.
            looped = result.stop_reason == "repetition"
            if looped or (json_schema is not None and result.parsed is None):
                log.warning(
                    "llm.json_reask" if not looped else "llm.loop_reask",
                    task=task,
                    provider=provider,
                    model=model,
                )
                with live_parts.listening(live.part), capture():
                    result = await client.complete(
                        model=model,
                        system=system,
                        user_text=user_text + (JSON_NUDGE if json_schema is not None else ""),
                        images=images,
                        json_schema=json_schema,
                        max_tokens=max_tokens,
                        reasoning_effort=reasoning_effort,
                        sampling=resolved_sampling,
                        **slot_kw,
                    )
                await self._record(task, provider, model, result.usage)
                _report(call, result.usage)
                if result.stop_reason == "repetition":
                    raise LlmBadResponseError(
                        f"{provider}: task {task!r} looped again after re-ask"
                    )
                if json_schema is not None and result.parsed is None:
                    raise LlmBadResponseError(
                        f"{provider}: invalid JSON for task {task!r} after re-ask"
                    )
        return result

    async def converse(
        self,
        task: str,
        *,
        system: str,
        messages: Sequence[LlmMessage],
        tools: Sequence[LlmTool] = (),
        max_tokens: int = DEFAULT_MAX_TOKENS,
        strength: str | None = None,
        effort_override: str | None = None,
        spec_override: str | None = None,
        sampling: Sampling | None = None,
        slot_role: SlotRole | None = None,
        conversation_key: str | None = None,
        chat_key: str | None = None,
        exact_slot: int | None = None,
        fill_slot: bool = False,
    ) -> LlmTurn:
        """One tool-aware turn for the agent loop. Unlike `complete` there is no
        JSON re-ask — tool calls are structured by the provider, and the loop
        owns retry/continuation. Usage is recorded per call like everything else.

        `effort_override` lets a caller steer how hard the model thinks for THIS
        turn (the sub-agent spawner sets it per child); it wins over the resolved
        effort but is still dropped for a non-reasoning model — same gate as a
        stored override, so a non-reasoning route never receives the param.
        `spec_override` steers the MODEL for this turn (the omnibox's per-conversation
        pick), outranking the resolved route; a malformed/can't-serve override is
        ignored. `conversation_key` names the chat conversation an interactive turn belongs
        to, so the disk store can save and restore it (FLASH_NEXT F4c); `chat_key` names the
        chat for placing it in its conversation's slot (`_place`), and `exact_slot` pins one
        claimed slot instead."""
        provider, model, reasoning_effort = await self._admitted(
            task, strength, spec_override, await self._route(task, strength, spec_override)
        )
        if effort_override is not None and _reasoning_capable(provider, model):
            reasoning_effort = effort_override
        resolved_sampling = self._resolve_sampling(provider, model, reasoning_effort, sampling)
        client = self._clients[provider]
        slot, placed = await self._place(task, provider, model, slot_role, chat_key, exact_slot)
        try:
            return await self._converse_in_slot(
                task,
                provider,
                model,
                reasoning_effort,
                resolved_sampling,
                client,
                system=system,
                messages=messages,
                tools=tools,
                max_tokens=max_tokens,
                slot_role=slot_role,
                conversation_key=conversation_key,
                chat_key=chat_key,
                exact_slot=exact_slot,
                slot=slot,
                fill_slot=fill_slot,
            )
        finally:
            await self._release(model, slot, placed)

    async def _converse_in_slot(
        self,
        task: str,
        provider: str,
        model: str,
        reasoning_effort: str | None,
        resolved_sampling: Sampling | None,
        client: LlmClient,
        *,
        system: str,
        messages: Sequence[LlmMessage],
        tools: Sequence[LlmTool],
        max_tokens: int,
        slot_role: SlotRole | None,
        conversation_key: str | None,
        chat_key: str | None,
        exact_slot: int | None = None,
        slot: int | None = None,
        fill_slot: bool = False,
    ) -> LlmTurn:
        """`converse` once its route and slot are chosen."""
        prepare_seq = await self._ensure_agent_prefix(
            task,
            provider,
            model,
            system,
            tools,
            reasoning_effort,
            slot_role=slot_role,
            conversation_key=conversation_key,
            slot=slot,
        )
        self._check_exact_slot(provider, model, slot, exact_slot)
        n_images = slot_roles.image_count(messages)
        video_tokens = slot_roles.message_video_tokens(messages)
        replay, chars, replayed_tokens = self._fit_replay(
            task,
            slot_role,
            provider,
            model,
            system=system,
            messages=messages,
            tools=tools,
            n_images=n_images,
            max_tokens=max_tokens,
            video_tokens=video_tokens,
            owner_on=await self._replay_on(provider, model),
        )
        start = time.perf_counter()
        async with (
            self._slot_pin(
                task,
                slot_role,
                provider,
                model,
                chars=chars,
                n_images=n_images,
                max_tokens=max_tokens,
                video_tokens=video_tokens,
                slot=slot,
                fill_slot=fill_slot,
            ) as (id_slot, max_tokens),
            self._narrated(
                task,
                provider,
                model,
                id_slot=id_slot,
                prompt_chars=chars,
                detail=None,
            ) as live,
        ):
            with (
                live_parts.listening(live.part),
                self._capture.scoped(
                    slot_roles.role_for(task, slot_role),
                    provider,
                    model,
                    system=system,
                    tools=tools,
                    reasoning_effort=reasoning_effort,
                ),
            ):
                turn = await client.converse(
                    model=model,
                    system=system,
                    messages=messages,
                    tools=tools,
                    max_tokens=max_tokens,
                    reasoning_effort=reasoning_effort,
                    sampling=resolved_sampling,
                    **({} if id_slot is None else {"id_slot": id_slot}),
                    **_replay_kw(replay),
                    **_keep_ram_kw(
                        task,
                        provider,
                        model,
                        chars=chars,
                        n_images=n_images,
                        video_tokens=video_tokens,
                    ),
                )
            _report(live.call, turn.usage)
            _note_chat_size(task, provider, turn.usage)
        turn = dataclasses.replace(turn, model=model, replayed_tokens=replayed_tokens)
        elapsed = time.perf_counter() - start
        if turn.stop_reason == "repetition":
            # Cut on a loop by the adapter: its usage is a guess, which must not calibrate or
            # move the prefix cache (the streamed twin's rule for a dropped stream).
            self._note_prefix_used(
                task,
                provider,
                model,
                system,
                tools,
                reasoning_effort,
                slot_role=slot_role,
                chat_key=chat_key,
                slot=slot,
            )
            await self._record(task, provider, model, turn.usage)
            return turn
        # A clip's frames are image tokens with no characters behind them.
        self._calibrate(provider, model, chars, n_images + bool(video_tokens), turn.usage)
        self._note_agent_turn(
            task,
            provider,
            model,
            turn.usage.input_tokens,
            system=system,
            tools=tools,
            reasoning_effort=reasoning_effort,
            slot_role=slot_role,
            conversation_key=conversation_key,
            chat_key=chat_key,
            output_tokens=turn.usage.output_tokens,
            cached_tokens=turn.usage.cached_tokens,
            prepare_seq=prepare_seq,
            tool_names=[c.name for c in turn.tool_calls],
            slot=slot,
            learn=exact_slot is None,
        )
        await self._record(task, provider, model, turn.usage)
        log.info(
            "llm.converse",
            task=task,
            provider=provider,
            model=model,
            stop_reason=turn.stop_reason,
            tool_calls=len(turn.tool_calls),
            input_tokens=turn.usage.input_tokens,
            cached_tokens=turn.usage.cached_tokens,
            output_tokens=turn.usage.output_tokens,
            elapsed_ms=round(elapsed * 1000),
            output_tokens_per_s=self._toks_per_s(turn.usage.output_tokens, elapsed),
        )
        return turn

    async def converse_stream(
        self,
        task: str,
        *,
        system: str,
        messages: Sequence[LlmMessage],
        tools: Sequence[LlmTool] = (),
        max_tokens: int = DEFAULT_MAX_TOKENS,
        strength: str | None = None,
        effort_override: str | None = None,
        spec_override: str | None = None,
        sampling: Sampling | None = None,
        slot_role: SlotRole | None = None,
        conversation_key: str | None = None,
        chat_key: str | None = None,
        exact_slot: int | None = None,
        fill_slot: bool = False,
        owner_watching: bool = False,
        stop_args: Callable[[ToolCallChunk], bool] | None = None,
    ) -> AsyncIterator[StreamPart]:
        """Stream a tool-aware turn for the agent loop (StreamPart events). Usage
        is recorded once from the closing LlmTurn — the streamed text chunks
        carry no usage, only the final turn does. `effort_override` steers the
        model's reasoning for this turn (gated to reasoning-capable models, like
        `converse`); `spec_override` steers the MODEL (the per-conversation pick),
        outranking the resolved route. `chat_key` and `exact_slot` choose the slot as in
        `converse`. `stop_args` is the caller's own watch on tool-call arguments: when it
        returns True the stream is dropped as `repetition`, exactly as the router's own loop
        watch drops one, whatever the budget."""
        provider, model, reasoning_effort = await self._admitted(
            task, strength, spec_override, await self._route(task, strength, spec_override)
        )
        if effort_override is not None and _reasoning_capable(provider, model):
            reasoning_effort = effort_override
        resolved_sampling = self._resolve_sampling(provider, model, reasoning_effort, sampling)
        client = self._clients[provider]
        slot, placed = await self._place(task, provider, model, slot_role, chat_key, exact_slot)
        # Closed explicitly: an owner's Stop closes THIS generator, and the inner one's own
        # cleanup (the abandoned-stream note, the slot pin's release) must run then, not
        # whenever the garbage collector gets to it.
        inner = self._stream_in_slot(
            task,
            provider,
            model,
            reasoning_effort,
            resolved_sampling,
            client,
            system=system,
            messages=messages,
            tools=tools,
            max_tokens=max_tokens,
            slot_role=slot_role,
            conversation_key=conversation_key,
            chat_key=chat_key,
            exact_slot=exact_slot,
            slot=slot,
            fill_slot=fill_slot,
            owner_watching=owner_watching,
            stop_args=stop_args,
        )
        try:
            async with contextlib.aclosing(inner):
                async for part in inner:
                    yield part
        finally:
            await self._release(model, slot, placed)

    async def _stream_in_slot(
        self,
        task: str,
        provider: str,
        model: str,
        reasoning_effort: str | None,
        resolved_sampling: Sampling | None,
        client: LlmClient,
        *,
        system: str,
        messages: Sequence[LlmMessage],
        tools: Sequence[LlmTool],
        max_tokens: int,
        slot_role: SlotRole | None,
        conversation_key: str | None,
        chat_key: str | None,
        exact_slot: int | None = None,
        slot: int | None = None,
        fill_slot: bool = False,
        owner_watching: bool = False,
        stop_args: Callable[[ToolCallChunk], bool] | None = None,
    ) -> AsyncGenerator[StreamPart]:
        """`converse_stream` once its route and slot are chosen."""
        final: LlmTurn | None = None
        start = time.perf_counter()
        prepare_seq = await self._ensure_agent_prefix(
            task,
            provider,
            model,
            system,
            tools,
            reasoning_effort,
            slot_role=slot_role,
            conversation_key=conversation_key,
            slot=slot,
        )
        self._check_exact_slot(provider, model, slot, exact_slot)
        n_images = slot_roles.image_count(messages)
        video_tokens = slot_roles.message_video_tokens(messages)
        replay, prompt_chars, replayed_tokens = self._fit_replay(
            task,
            slot_role,
            provider,
            model,
            system=system,
            messages=messages,
            tools=tools,
            n_images=n_images,
            max_tokens=max_tokens,
            video_tokens=video_tokens,
            owner_on=await self._replay_on(provider, model),
        )
        # A truncated stream is re-issued as one whole answer. It is watched for a loop like
        # every call, but it has no live reader and no out-of-room check, so it keeps the base
        # budget.
        base_max_tokens = max_tokens
        pin = _PinWatch()
        dropped = False
        async with (
            self._slot_pin(
                task,
                slot_role,
                provider,
                model,
                chars=prompt_chars,
                n_images=n_images,
                max_tokens=max_tokens,
                video_tokens=video_tokens,
                slot=slot,
                fill_slot=fill_slot,
                owner_watching=owner_watching,
                watch=pin,
            ) as (id_slot, max_tokens),
            self._narrated(
                task,
                provider,
                model,
                id_slot=id_slot,
                prompt_chars=prompt_chars,
                detail=_reading(messages),
            ) as live,
        ):
            call = live.call
            slot_kw: dict[str, Any] = {} if id_slot is None else {"id_slot": id_slot}
            slot_kw.update(_replay_kw(replay))
            slot_kw.update(
                _keep_ram_kw(
                    task,
                    provider,
                    model,
                    chars=prompt_chars,
                    n_images=n_images,
                    video_tokens=video_tokens,
                )
            )
            # Tracked so a truncated stream can be recovered ONLY when nothing visible has
            # been shown yet: re-issuing after answer text has streamed would replay it to
            # the reader. Reasoning chunks don't count — they are a scratch channel the PWA
            # renders as transient thinking, not the answer.
            answered = False
            reasoned = 0  # chars of reasoning already streamed, so a recovery can't repeat it
            argued = 0  # of which tool-call arguments, which a dropped turn's usage still counts
            # The loop watch is the adapter's (`repetition.watched`), on every call. What stays
            # here is what only the router knows: a caller's `stop_args`, and whether the pool
            # still has room for a stream let run past the base budget.
            filled = max_tokens > base_max_tokens
            said: list[str] = []
            thought: list[str] = []
            try:
                upstream = client.converse_stream(
                    model=model,
                    system=system,
                    messages=messages,
                    tools=tools,
                    max_tokens=max_tokens,
                    reasoning_effort=reasoning_effort,
                    sampling=resolved_sampling,
                    **slot_kw,
                )
                async for part in upstream:
                    await live.part(part)
                    if isinstance(part, PromptProgress):
                        continue
                    if isinstance(part, LlmTurn):
                        part = dataclasses.replace(  # noqa: PLW2901 - the stamped turn IS the part
                            part, model=model, replayed_tokens=replayed_tokens
                        )
                        if part.stop_reason == "repetition" and pin.prompt_tokens:
                            # The adapter dropped it on a loop and could only guess the prompt.
                            part = dataclasses.replace(  # noqa: PLW2901
                                part,
                                usage=dataclasses.replace(
                                    part.usage, input_tokens=pin.prompt_tokens
                                ),
                            )
                        final = part
                        _report(call, part.usage)
                        _note_chat_size(task, provider, part.usage)
                    elif isinstance(part, TextChunk):
                        answered = True
                        said.append(part.text)
                    elif isinstance(part, ReasoningChunk):
                        reasoned += len(part.text)
                        # Kept even unwatched: a caller's `stop_args` can drop the stream too.
                        thought.append(part.text)
                    elif isinstance(part, ToolCallChunk):
                        argued += len(part.text)
                    yield part
                    if isinstance(part, LlmTurn):
                        continue
                    looping = (
                        stop_args is not None
                        and isinstance(part, ToolCallChunk)
                        and stop_args(part)
                    )
                    if looping or (filled and pin.out_of_room()):
                        # Closing the stream drops the request, which frees the slot at once.
                        # A failed close must not turn a planned stop into an error.
                        with contextlib.suppress(Exception):
                            await _aclose(upstream)
                        dropped = True
                        stop: StopReason = "repetition" if looping else "max_tokens"
                        log.warning(
                            "llm.stream_stopped",
                            task=task,
                            model=model,
                            stop=stop,
                            by="caller" if looping else "router",
                        )
                        text, reasoning = "".join(said), "".join(thought)
                        final = LlmTurn(
                            text=text,
                            tool_calls=(),
                            stop_reason=stop,
                            # No usage arrives on a dropped stream: the prompt is the pin's
                            # estimate (or ~4 chars a token where no pool placed it) and the
                            # output ~4 chars a token; neither calibrates.
                            usage=LlmUsage(
                                pin.prompt_tokens or prompt_chars // 4,
                                (len(text) + reasoned + argued) // 4,
                            ),
                            reasoning=reasoning,
                            model=model,
                            replayed_tokens=replayed_tokens,
                        )
                        _report(call, final.usage)
                        yield final
                        break
            except LlmStreamTruncatedError:
                # The stream was cut before any finish_reason (llm/errors.py). The ROUND is
                # intact — the prompt is unchanged and nothing was committed — so re-issue it
                # as one whole answer and replay the completed turn as parts. That answer is
                # streamed too (there is no unstreamed path, owner 2026-12-16) and asks once
                # more if it is cut. This is the difference between an agent losing a sitting
                # and an agent taking one slower step.
                if answered:
                    raise  # answer text already reached the reader; a retry would duplicate it
                log.warning("llm.stream_truncated_retry", task=task, provider=provider, model=model)
                with live_parts.listening(live.part):
                    turn = await client.converse(
                        model=model,
                        system=system,
                        messages=messages,
                        tools=tools,
                        max_tokens=min(max_tokens, base_max_tokens),
                        reasoning_effort=reasoning_effort,
                        sampling=resolved_sampling,
                        **slot_kw,
                    )
                await live.begin()
                # Replayed in the order a live stream would have produced them, so a consumer
                # that switches on part type cannot tell the recovered turn from a clean one.
                # Only the part that never streamed. The truncated attempt already emitted
                # its reasoning prefix, and replaying the whole thing would show the reader
                # (and the transcript) the same thinking twice.
                if turn.reasoning and len(turn.reasoning) > reasoned:
                    yield ReasoningChunk(text=turn.reasoning[reasoned:])
                if turn.text:
                    yield TextChunk(text=turn.text)
                final = dataclasses.replace(turn, model=model, replayed_tokens=replayed_tokens)
                _report(call, turn.usage)
                yield final
            finally:
                # A stream the owner STOPS never reaches the tail below: GeneratorExit is
                # thrown at a `yield`, so `_note_agent_turn` and everything after it is
                # skipped. The prompt was still sent and the slot still grown, so the store's
                # restored-but-unused memo would stay set for the rest of this process — and
                # `restore_if_lost` returns False on it before it reads /slots at all, making
                # the owner's NEXT turn pay the prefill this store exists to prevent.
                # `live.begun` is still False only if nothing ever arrived, in which case no
                # slot was touched and there is nothing to retire.
                if final is None and live.begun:
                    self._note_prefix_used(
                        task,
                        provider,
                        model,
                        system,
                        tools,
                        reasoning_effort,
                        slot_role=slot_role,
                        chat_key=chat_key,
                        slot=slot,
                    )
        if final is not None and (dropped or final.stop_reason == "repetition"):
            # A stream the router or the adapter dropped (a loop, or a pool out of room), like
            # an owner's Stop:
            # the slot was grown, so the restored memo is retired, but its usage is an estimate
            # that must not move the prefix cache.
            self._note_prefix_used(
                task,
                provider,
                model,
                system,
                tools,
                reasoning_effort,
                slot_role=slot_role,
                chat_key=chat_key,
                slot=slot,
            )
            await self._record(task, provider, model, final.usage)
        elif final is not None:
            elapsed = time.perf_counter() - start
            # The exact token count for the characters we just sent — the only free, exact
            # calibration this box offers, and it arrives on every turn.
            self._calibrate(
                provider, model, prompt_chars, n_images + bool(video_tokens), final.usage
            )
            self._note_agent_turn(
                task,
                provider,
                model,
                final.usage.input_tokens,
                system=system,
                tools=tools,
                reasoning_effort=reasoning_effort,
                slot_role=slot_role,
                conversation_key=conversation_key,
                chat_key=chat_key,
                output_tokens=final.usage.output_tokens,
                cached_tokens=final.usage.cached_tokens,
                prepare_seq=prepare_seq,
                tool_names=[c.name for c in final.tool_calls],
                slot=slot,
                learn=exact_slot is None,
            )
            await self._record(task, provider, model, final.usage)
            log.info(
                "llm.converse_stream",
                task=task,
                provider=provider,
                model=model,
                stop_reason=final.stop_reason,
                tool_calls=len(final.tool_calls),
                input_tokens=final.usage.input_tokens,
                cached_tokens=final.usage.cached_tokens,
                output_tokens=final.usage.output_tokens,
                elapsed_ms=round(elapsed * 1000),
                output_tokens_per_s=self._toks_per_s(final.usage.output_tokens, elapsed),
            )


def build_router(
    settings: Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    sleep: Callable[[float], Awaitable[None]] | None = None,
    recorder: UsageRecorder | None = None,
    overrides_loader: Callable[[], Awaitable[Mapping[str, Mapping[str, str]]]] | None = None,
    local_windows_loader: Callable[[], Awaitable[Mapping[str, int]]] | None = None,
    residency: LocalAdmitter,
    slots_probe: prefill.SlotsReader | None = None,
    kv_prefix: "kv_prefix_mod.KvPrefixStore | None" = None,
    engine_loader: Callable[[], Awaitable[engines.Engine]] | None = None,
    admission_gate: Callable[[], Awaitable[bool]] | None = None,
    pool_guard: kv_pool_guard_mod.KvPoolGuard | None = None,
    engine_efforts_loader: Callable[[], Awaitable[EngineEfforts]] | None = None,
    slot_placer: SlotPlacer | None = None,
) -> LlmRouter:
    """Wire the three providers from settings; transport/sleep injectable for tests.
    `overrides_loader` supplies the live DB-backed per-task overrides;
    `local_windows_loader` the live per-model context-window overrides.

    Residency admission (evict-to-make-room before a local load) is NOT an opt-in the
    caller can forget: the gateway never self-evicts (`swap: false`), so an unadmitted
    local load co-loads past the unified-memory budget and hard-locks the box (it did —
    the worker used to build an unadmitted router). `residency` is therefore REQUIRED.

    It used to be optional, with a `_default_residency` built from `settings` for callers
    that passed none. That default was the weaker of two gates: it carried no `hold_loader`,
    so `_held_names()` returned an empty set — and empty means *not held*, i.e. admit
    everything. An operator reservation could be enforced on the API's coordinator and be
    invisible on this one. It had no `box_lock` either, so its `ensure_room` evicted without
    loading and left the client to trigger the load unserialized.

    Nothing in production ever used it: `main.py` and `worker.py` are the only two
    `build_router` callers and both pass their own fully-wired coordinator. It existed only
    to be silently wrong for whoever forgot. Deleting it is what makes "one way in" true by
    construction rather than by convention — a caller that has no coordinator now fails to
    compile instead of getting a gate that answers differently.

    `slots_probe` is the gateway's `/slots` reader, and is what turns the prefill diagnostic
    on (jbrain.llm.prefill). Optional in the way admission is NOT: this one only reads,
    so a caller that omits it loses a log line, not the box.

    `engine_loader` (the process's ActiveEngine) turns on the engine remap (plan §4c) and
    `admission_gate` the engine switch's drain (jbrain.llm.drain); both production callers
    pass the same instances their residency coordinator reads.

    `pool_guard` (jbrain.llm.kv_pool_guard) keeps a pooled model's shared KV from overrunning
    and catches a stale slot layout. One per process, shared with anything else that pins slots
    there (the api's jcode proxy), so its decisions serialize and its pending calls are seen.
    Without it a pooled model's calls are still capped, off the catalog alone.

    `slot_placer` places a pooled call in a slot (jbrain.llm.slot_map) where the process has no
    disk store of its own: the worker's broker to the api. The api's store places directly.

    `engine_efforts_loader` (an `engine_effort.EngineEffortCache`'s `get`) applies the owner's
    per-engine reasoning levels to calls that run on Flash-Next; without it they keep their
    Standard effort."""
    extra: dict[str, Any] = {"transport": transport}
    if sleep is not None:
        extra["sleep"] = sleep
    clients: dict[str, LlmClient] = {
        local_catalog.LOCAL_PROVIDER: OpenAiCompatClient(
            settings.local_llm_url,
            "",
            provider="local",
            timeout=settings.local_llm_timeout,
            **extra,
        ),
    }
    default_model = box_default_model(settings)
    return LlmRouter(
        clients,
        resolve_tasks(settings.llm_tasks, default_model),
        recorder=recorder,
        tiers=resolve_tiers(settings.llm_tiers, default_model),
        pinned=frozenset(live_overrides(settings.llm_tasks)),
        pinned_tiers=frozenset(live_overrides(settings.llm_tiers)),
        default_model=default_model,
        vision_model=box_vision_model(settings),
        overrides_loader=overrides_loader,
        local_windows_loader=local_windows_loader,
        residency=residency,
        slots_probe=slots_probe,
        local_enabled=settings.local_llm_enabled,
        kv_prefix=kv_prefix,
        engine_loader=engine_loader,
        admission_gate=admission_gate,
        pool_guard=pool_guard,
        engine_efforts_loader=engine_efforts_loader,
        slot_placer=slot_placer,
    )
