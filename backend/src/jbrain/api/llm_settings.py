"""Runtime-editable per-task LLM routing + reasoning effort.

The settings screen reads the catalog of providers/efforts and every task's
EFFECTIVE choice, and writes per-task overrides into app.settings
(LLM_TASK_OVERRIDES_KEY). The router merges those over env/defaults on each call,
so this endpoint is the live control surface — no restart. Owner-only is
implicit pre-P7; the store's RLS enforces it regardless.
"""

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Literal, cast

import structlog
import yaml
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from jbrain import box_events, queue
from jbrain.agent.agents import AGENTS
from jbrain.agent.priming import jerv_prime_inputs, jerv_prime_spec
from jbrain.agent.toolregistry import ToolRegistry
from jbrain.api.deps import OwnerDep, PrincipalDep, SettingsDep, owner_only
from jbrain.api.notes import ctx_for
from jbrain.config import Settings
from jbrain.db.session import SessionContext
from jbrain.host_metrics import read_memory_gb, read_page_cache_gb
from jbrain.llm import (
    drain,
    engine_effort,
    gpu_guard,
    launch_flags,
    llama_swap_config,
    local_catalog,
    local_weights,
    slot_roles,
)
from jbrain.llm import engine as engines
from jbrain.llm import kv_prefix as kv_prefix_mod
from jbrain.llm import router as llm_router
from jbrain.llm.errors import LlmError
from jbrain.llm.kv_prefix import KvPrefixStore
from jbrain.llm.launch_flags import _FLASH_ATTENTION_OFF

# Re-exported (callers and tests read it here); it lives beside the validator now.
from jbrain.llm.launch_flags import EXTRA_ARG_FLAGS as EXTRA_ARG_FLAGS
from jbrain.llm.local_gateway import (
    LocalGateway,
    LocalGatewayClient,
    LocalGatewayError,
    parse_spec_counters,
)
from jbrain.llm.providers import (
    REASONING_DEFAULT,
    REASONING_EFFORTS,
    id_for_spec,
    provider_choices,
    supports_reasoning,
)
from jbrain.llm.residency import ResidencyCoordinator, ResidencyError
from jbrain.llm.router import (
    _PRIMARY_MODEL_TASK,
    CODE_TASKS,
    CODE_TIER,
    EFFORT_TIERS,
    JCODE_EXECUTOR_TASK,
    JCODE_PLANNER_TASK,
    TASK_DEFAULTS,
    TASK_REASONING_BUCKET,
    TASK_REASONING_DEFAULTS,
    _split_spec,
    task_tier,
)
from jbrain.llm.types import LlmTool
from jbrain.settings_store import (
    JCODE_PLANNER_SAME,
    LLM_KV_PREFIX_BUDGET_GB_MAX,
    LLM_KV_PREFIX_BUDGET_GB_MIN,
    LLM_SLOT_IDLE_TIMEOUT_MIN_MAX,
    LLM_SLOT_IDLE_TIMEOUT_MIN_MIN,
    LLM_TASK_OVERRIDES_KEY,
    SqlSettingsStore,
)

log = structlog.get_logger()

# Owner-only at the router, so a route added here cannot admit a member, share or intake
# cookie by being written against bare PrincipalDep (tests/unit/test_route_auth_matrix.py).
router = APIRouter(dependencies=[Depends(owner_only)])

# Human labels for each routed task — the screen lists every TASK_DEFAULTS key.
TASK_LABELS: dict[str, str] = {
    "agent.turn": "Agent turn",
    "agent.vision": "Agent image analysis",
    "intake.materialize": "Intake materialize",
    "fact.adjudicate": "Fact adjudicate",
    "entity.disambiguate": "Entity disambiguate",
    "correction_note.extract": "Correction extract",
    "vision.ocr": "Vision OCR",
    "vision.caption": "Vision caption",
    "video.summarize": "Video summary",
    "research.title": "Research report title",
    "session.title": "Chat title",
    "music.title": "Song title",
    "music.lyrics": "Song lyric check",
    "agent.script_repair": "Wrong-language word fix",
    "browse.step": "Browser agent step",
    "agent.tool_review": "Tool-use review",
    "wiki.rewrite": "Wiki rewrite",
    "wiki.ground": "Wiki grounding",
    "wiki.lint.contradiction": "Wiki lint — contradiction",
    "wiki.lint.stale": "Wiki lint — stale claim",
    "triage.classify": "Inbox triage",
    "pet.turn": "JPet — reply",
    "pet.thought": "JPet — idle thought",
    "pet.statue": "JPet — statue sculptor",
}

# The research-report title is NOT independently routable: it runs on the chat's own model
# (external.report_titler passes the turn's model; the router also has it follow agent.turn via
# _FOLLOW_PRIMARY_MODEL). Hiding it from the per-task picker avoids offering a control that
# does nothing — and stops a stale pick from swapping in a second model just to name a report.
# It stays in TASK_DEFAULTS (the router still routes it).
#
# `session.title` follows agent.turn the same way (agent/chat_title.py).
#
# `music.title` follows agent.turn the same way (music/title.py).
#
# `agent.script_repair` follows agent.turn too (agent/script_guard.py).
#
# `browse.step` is hidden for the same reason: the browse sub-agent follows agent.turn, so a
# picker entry for it would be a control that does nothing.
#
# `agent.tool_review` follows agent.turn too (toolreview/judge.py): the review must run on the
# box's own model, so a separate pick could only ever point it somewhere it refuses to run.
_HIDDEN_TASKS: frozenset[str] = frozenset(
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
# Following agent.turn's MODEL does not make a task's reasoning LEVEL meaningless: the router
# still applies a per-engine level to a followed task. So the browse step stays on the
# per-engine reasoning list (named there, since no picker row names it) — its level sets how
# long each click thinks.
_EFFORT_HIDDEN_TASKS: frozenset[str] = _HIDDEN_TASKS - {"browse.step"}


# Tasks that send image content to the model and so require a vision-capable provider:
# the ingest vision.* tasks plus the agent's analyze_image route (agent.vision). The
# screen filters these to vision choices; the PUT enforces it server-side.
is_vision_task = llm_router.is_vision_task


# Provider ids are no longer a fixed set: enabling local hosting adds one id per
# provisioned catalog model. The PUT validates the id against the live choices
# instead of a Literal — see update_llm_settings.
ReasoningEffort = Literal["none", "low", "medium", "high"]


def get_settings_store(request: Request) -> SqlSettingsStore:
    return cast(SqlSettingsStore, request.app.state.settings_store)


SettingsStoreDep = Annotated[SqlSettingsStore, Depends(get_settings_store)]


def get_local_gateway(request: Request) -> LocalGatewayClient:
    return cast(LocalGatewayClient, request.app.state.local_gateway)


LocalGatewayDep = Annotated[LocalGatewayClient, Depends(get_local_gateway)]


def get_residency(request: Request) -> ResidencyCoordinator | None:
    """The box's evictor/restorer, or None on a build without it wired (never in prod;
    tolerated so the load / plan-load endpoints degrade to a plain warm)."""
    return cast(ResidencyCoordinator | None, getattr(request.app.state, "residency", None))


ResidencyDep = Annotated[ResidencyCoordinator | None, Depends(get_residency)]


def get_agent_registry(request: Request) -> ToolRegistry | None:
    """The tool registry, or None on a build without the agent wired — the source of
    jerv's tool schemas for a load's persona+tools prime (a persona-only warm otherwise)."""
    return cast("ToolRegistry | None", getattr(request.app.state, "agent_registry", None))


AgentRegistryDep = Annotated["ToolRegistry | None", Depends(get_agent_registry)]


# served_model (what the gateway reports/loads) ↔ catalog id (what the screen uses).
_SERVED_TO_ID = {m.served_model: m.id for m in local_catalog.CATALOG}


async def _loaded_ids(settings: Settings, gateway: LocalGatewayClient) -> set[str]:
    """Catalog ids currently resident in the gateway. Empty when hosting is off or
    the gateway is unreachable — runtime state never blocks the settings screen."""
    if not settings.local_llm_enabled:
        return set()
    return {_SERVED_TO_ID[s] for s in await gateway.running() if s in _SERVED_TO_ID}


class ProviderInfo(BaseModel):
    id: str
    label: str
    supports_reasoning: bool
    # The screen filters vision tasks to vision-capable choices.
    supports_vision: bool


class TaskInfo(BaseModel):
    id: str
    label: str
    # The effective provider id; falls back to the raw spec when it is off-menu.
    provider: str
    # Effort for a reasoning-capable provider (a local gpt-oss/GLM/Qwen); null
    # for non-reasoning models.
    reasoning_effort: str | None
    # The "provider:model" the task actually RUNS on with the active engine. Equal to the pick
    # unless the engine remaps it (FLASH_NEXT_ENGINE_PLAN §4c): every local pick runs on
    # Flash-Next while it serves, and a Flash-Next pick runs on the task default while
    # Standard serves. The stored pick is never rewritten; this is what to mark beside it.
    effective_spec: str = ""
    # True when `effective_spec` differs from the pick, with the owner's sentence for it
    # ("→ Pooled (engine active)").
    remapped: bool = False
    remap_note: str | None = None


# The screen's names for the role groups a per-engine level can be set on (router.EFFORT_TIERS).
EFFORT_TIER_LABELS: dict[str, str] = {
    "high": "High reasoning",
    "medium": "Medium reasoning",
    "low": "Low reasoning",
    "vision": "Vision",
    CODE_TIER: "Code mode",
}

# Code mode's roles are not router tasks, so the settings screen has no pick to read a name
# from; the snapshot carries theirs.
CODE_TASK_LABELS: dict[str, str] = {
    JCODE_EXECUTOR_TASK: "Code mode — executor",
    JCODE_PLANNER_TASK: "Code mode — planner",
}


class EngineEffortTierOut(BaseModel):
    id: str
    label: str
    # The owner's level for this tier on the engine, or null (its tasks keep today's effort).
    level: str | None
    # What a task in this tier with no row of its own and no stored Standard effort runs at
    # when `level` is null — the bucket default the router sends; null = no level is sent and
    # the model uses its own default.
    default: str | None


class EngineEffortTaskOut(BaseModel):
    id: str
    tier: str | None
    # The row's name, for a task the screen has no pick to name it from (code mode's roles);
    # null for a routed task, named by its pick.
    label: str | None = None
    # The owner's level for this task on the engine, or null (it inherits).
    level: str | None
    # What it runs at while `level` is null: its tier's level, else today's Standard effort
    # (the stored per-task effort, else the bucket default). Null = no level is sent.
    fallback: str | None
    fallback_source: Literal["tier", "standard"]
    # `level` if set, else `fallback` — what a call on this engine carries absent a per-call
    # override (an agent turn's picked level still wins).
    effective: str | None
    # Whether the task runs on this engine right now (it is active and the task's effective
    # route is local; for code mode's roles, code mode is enabled).
    applies: bool


class EngineEffortOut(BaseModel):
    """The owner's reasoning levels on one engine (jbrain.llm.engine_effort): per tier, and per
    task overriding its tier. Independent of the Standard per-task efforts above."""

    label: str
    # The catalog label of the one model the engine serves (Flash-Next or a Qwen4), so the
    # screen names what is really loaded instead of guessing from the catalog. Null when the
    # engine serves a roster.
    model_label: str | None = None
    # The engine is the effective one, so these levels are what local calls carry now.
    active: bool
    # The levels the engine's model honors, in display order.
    levels: list[str]
    # What a task with NO level runs at on this engine: no level is sent, so the model's own
    # template default applies (Flash-Next: thinking on, at our `high`). A null `effective`
    # below means this, not "low" or "off". Null when the catalog does not say.
    model_default: str | None = None
    tiers: list[EngineEffortTierOut]
    tasks: list[EngineEffortTaskOut]
    # Whether the engine's model is shown its own earlier thinking on each step: the owner's
    # toggle, on unless turned off (PUT /settings/llm/engine-replay/{engine}).
    replay_reasoning: bool = True
    # Whether the model's chat template can take that replay at all. While false the toggle
    # changes nothing, and the screen says so.
    replay_supported: bool = False


class KvPoolSlotOut(BaseModel):
    """One role sharing a KV pool, and the most it may hold in whichever slot it occupies.
    Slots float since the warm slot pool (docs/plans/WARM_SLOT_POOL_PLAN.md), so a row is a
    role, not a slot id: `slot` is the row's index, kept for clients that key rows by it."""

    slot: int
    role: str
    label: str
    cap: int
    # No role spills to another since slots float; always null, kept for older clients.
    overflow: str | None = None
    # The chat pair is retired (folded into the slot map); always false, kept for older clients.
    chat_pair: bool = False
    # "warm_prefix" while the role holds a warm slot, as this api process knows it; else null.
    holds: str | None = None
    # The role keeps a warm bare copy of its one prefix in some slot.
    stable_prefix: bool = False
    # The slot holding its warm prefix now, or null.
    warm_slot: int | None = None
    # How many slots the role occupies now (its warm slot and its conversations).
    slots_held: int = 0


class KvPoolLiveSlotOut(BaseModel):
    """One of the pool's slots as the api's slot map knows it now."""

    slot: int
    # "free", "warm" or "conversation".
    state: str
    role: str | None = None
    cap: int
    # Wall-clock seconds of its last use, or null when unused since the api started.
    last_used: float | None = None
    # A call is placed there now.
    claimed: bool = False


class KvPoolOut(BaseModel):
    """A model's shared `--kv-unified` pool (FLASH_NEXT_ENGINE_PLAN §4a) — the served shape the
    window and slot controls cannot change, so the drawer shows it instead of them."""

    n_ctx: int
    slots: list[KvPoolSlotOut]
    # llama-server's `-np`: slots float among the roles above.
    n_slots: int = 0
    live: list[KvPoolLiveSlotOut] = []


def _kv_pool_out(
    pool: slot_roles.KvPool | None, served_model: str | None = None
) -> KvPoolOut | None:
    if pool is None:
        return None
    rows = [] if served_model is None else kv_prefix_mod.process_slot_rows(served_model)
    roles = [r.get("role") for r in rows]
    warm = {r.get("role"): r.get("slot") for r in rows if r.get("state") == "warm"}
    return KvPoolOut(
        n_ctx=pool.n_ctx,
        n_slots=pool.n_slots,
        slots=[
            KvPoolSlotOut(
                slot=i,
                role=r.role.value,
                label=r.label,
                cap=r.cap_tokens,
                holds="warm_prefix" if r.role.value in warm else None,
                stable_prefix=r.stable_prefix,
                warm_slot=_int_or_none(warm.get(r.role.value)),
                slots_held=roles.count(r.role.value),
            )
            for i, r in enumerate(pool.reservations)
        ],
        live=[
            KvPoolLiveSlotOut(
                slot=int(cast(int, r["slot"])),
                state=str(r["state"]),
                role=_str_or_none(r.get("role")),
                cap=int(cast(int, r["cap"])),
                last_used=_float_or_none(r.get("last_used")),
                claimed=bool(r.get("claimed")),
            )
            for r in rows
        ],
    )


def _int_or_none(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _str_or_none(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _float_or_none(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


class LocalModelInfo(BaseModel):
    """A catalog model for the 'Manage local models' drawer — what it is, whether
    it is offered for routing, and (for an un-provisioned model) whether the operator
    has queued it for install. Provisioning runs during the next update one-shot; the
    drawer follows it live via download_gb."""

    id: str
    label: str
    # Provisioned on the box (in LOCAL_MODELS) — the weights are installed and it CAN be
    # made available. The Catalog tab's install/uninstall state.
    enabled: bool
    # Effective-available to the router: provisioned AND not marked unavailable by the
    # operator. Only these show in the Available/Resident tabs and can be staged/loaded. A
    # per-owner runtime toggle (the Catalog's Available switch) that keeps the weights.
    available: bool
    # Queued for provisioning from the PWA but not yet on the box (in the install
    # queue and not enabled). The next update downloads it and flips it to enabled.
    queued: bool
    # Queued for uninstall from the PWA but still provisioned (in the remove queue
    # and still enabled). The next update drops it from LOCAL_MODELS — and, guarded,
    # prunes its weights — and it leaves the roster on its own once enabled flips.
    remove_queued: bool
    # Runtime state from the gateway (best-effort): True when resident in memory.
    # Always False when hosting is off or the gateway can't be reached.
    loaded: bool
    supports_vision: bool
    supports_tools: bool
    # Honors a reasoning level (gpt-oss harmony effort / GLM thinking / a Qwen hybrid
    # toggle) — the agent-model sheet shows its per-conversation effort control only
    # for these, mirroring the provider-level flag on ProviderInfo.
    supports_reasoning: bool
    tiers: list[str]
    quant: str
    # Catalog's nominal download estimate — always present, drives the un-provisioned
    # rows the operator could still install.
    size_gb: float
    # The REAL measured size of the provisioned weights on disk, or null when the
    # model isn't on this box (so the drawer can show the true footprint for what's
    # installed and the estimate for what isn't).
    disk_gb: float | None
    # Bytes on disk for this model's directory (partial downloads included), in GB,
    # or null when nothing is downloaded yet / hosting is off. Drives the live
    # install-progress bar: download_gb / size_gb is the percentage while a queued
    # model is being provisioned by an update.
    download_gb: float | None
    # What an install downloads into this entry's own folder: `size_gb`, except for an entry
    # that serves another's files too (Gufo's, `weights_from`), the progress bar's denominator.
    own_size_gb: float
    # The weights a load actually pins: `disk_gb` (else `size_gb`) less what the engine serves
    # memory-mapped from disk (Flash-Next's engram table). The memory bar's weights segment —
    # `disk_gb` alone would add ~28 GiB the GPU never holds.
    resident_weights_gb: float
    note: str
    # The model's catalog default context window — the gateway's `-c` absent an
    # override (the size picker's "no override" value).
    context_window: int
    # The model's native maximum window — the ceiling the drawer caps the size picker
    # at, so the operator can raise `-c` toward what the weights support (not just the
    # conservative default). The picker's KV-cache estimate flags when a big one won't fit.
    max_context_window: int
    # The operator's per-model override (tokens), or null to use the default. Drives
    # the size picker's current value; editable only while the model isn't resident.
    context_window_override: int | None
    # Estimated KV-cache size (GB) at the EFFECTIVE window (override or default) AND slot
    # count — the context portion of the model's memory-bar segment. An estimate, not a
    # measurement (see local_catalog.kv_gb_per_128k); a second slot doubles it, and so does
    # `--swa-full` on a sliding-window model. Always derived from local_catalog.footprint_gb
    # so this can never drift from the number the eviction budget uses.
    kv_gb: float
    # llama-server `-np` slot count: 1 (single slot, the default) or 2 (a dedicated
    # interactive keep-warm slot beside the background one, so the jerv prefix isn't evicted
    # by title/background traffic — docs/runbooks/STRIX_HALO_SETUP.md). Editable only while
    # the model isn't resident; a change doubles the model's KV footprint.
    parallel_slots: int
    # True when raising `parallel_slots` above 1 would COST this model its disk prompt cache.
    # A recurrent MTP-hybrid serves with `--spec-type draft-mtp`, and the generator strips
    # speculation above one slot; `--slot-save-path` is then withheld, because a
    # plain-recurrent restore has no context checkpoints and can only restore garbage. That
    # reasoning is right — the bug was that it was SILENT, so protecting the prefix quietly
    # deleted the durable copy of it (and the box grew an empty `.kvslots` folder that read as
    # "configured"). Surfaced so the screen can say so before the owner spends the trade.
    slots_drop_disk_cache: bool
    # The largest `parallel_slots` the PUT accepts for this model (`slots_max`): 2 for a
    # standard entry; a pooled model's slot count, the only value it accepts.
    parallel_slots_max: int = 2
    # The catalog's own slot count — what `parallel_slots` reads when no override is saved (1
    # everywhere but Flash-Next's pool), so the drawer can mark which option is the default.
    default_slots: int = 1
    # The shared pool and its role-pinned slots, or null for a model whose slots split `-c`
    # evenly. When set, the window and slot overrides are fixed (their PUTs refuse a change).
    kv_pool: KvPoolOut | None = None
    # Which on-box engine serves this model (jbrain.llm.engine). A model of the engine that is
    # not running cannot be loaded or picked; the drawer still lists it so its weights can be
    # installed and removed from the PWA (FLASH_NEXT_ENGINE_PLAN §5).
    engine: str = engines.DEFAULT_ENGINE
    # Whether the Load button can work RIGHT NOW, and if not, the sentence saying why — the
    # same text the load route's 409 carries ("Runs on the Flash-Next engine — switch engines
    # to load it"), so the button is disabled with a reason instead of failing silently.
    loadable_now: bool = True
    blocked_reason: str | None = None
    # Keep this model resident: the coordinator evicts pinned models LAST. The answer to a
    # 4.3 GB pet model displacing a 59 GB assistant, which no ranking by size could have got
    # right — see `LLM_LOCAL_KEEP_LOADED_KEY`. A last resort, not a lock: a model big enough
    # that nothing else frees the room still evicts a pinned one, so the operator can never
    # be refused a load by a pin they set and forgot.
    keep_loaded: bool
    # `--image-min-tokens`: the FLOOR an image is encoded to, and the knob for whether small
    # text in a photo survives to the model. None on a text-only entry (no projector, so a
    # floor would do nothing) and on a vision entry left at the catalog value.
    image_min_tokens: int | None
    # The catalog's own floor, so the drawer can mark it "(default)" and store null for it
    # rather than persisting a redundant override row.
    image_min_tokens_default: int | None
    # The K/V cache type it is served and priced at, and the types the owner may pick
    # (GUFO_ENGINE_PLAN G2). None and empty where the type is fixed by its flags.
    kv_type: str | None = None
    kv_types: list[str] = []


class LoadedModelsOut(BaseModel):
    """Result of an unload (and the shape the screen polls): the catalog ids still
    resident, plus whether the gateway answered at all."""

    loaded: list[str]
    reachable: bool


class EvictionVictimOut(BaseModel):
    """One model the staged load would evict — catalog id + label + its resident
    footprint (GB), so the screen can mark it on the memory bar."""

    id: str
    label: str
    gb: float


class LoadPlanOut(BaseModel):
    """The dry-run for the settings screen's stage preview: what loading `model_id`
    would evict right now, and where the box would land — no side effects. The Load
    button then commits it (the load endpoint runs the same eviction for real)."""

    model_id: str
    # False when the box can't be measured (hosting off / gateway or meminfo
    # unreadable): the screen can't show an eviction preview, only offer the load.
    measured: bool
    # Already resident → loading is a no-op; fits → loads with no eviction.
    already_resident: bool
    fits: bool
    # Even evicting everything leaves it over the free-RAM floor (it takes the box).
    over: bool
    # Even evicting everything, the model can't fit total RAM — the load is refused (a
    # commit would 409). The screen disables "Load" and says why.
    over_box: bool
    victims: list[EvictionVictimOut]
    # Model memory now and projected after the load, the free-RAM floor, and total. With
    # the ledger wired (production) these are DECLARED charge sums — the same numbers the
    # admission decides on and the memory bar draws — not a whole-box measurement; only
    # the no-ledger fallback planner reports measured used here.
    resident_gb: float
    projected_gb: float
    ceiling_gb: float
    total_gb: float


class HostMemory(BaseModel):
    """Unified-memory gauge for the drawer's meter (None off Linux). On Strix Halo
    the iGPU shares system RAM, so this is the real headroom for loading models."""

    total_gb: float
    used_gb: float
    # Page cache (/proc/meminfo `Cached`), which `used_gb` INCLUDES. Broken out so the meter can
    # name it instead of burying it: the bar drew `used` minus each resident model's catalog
    # estimate and called the remainder "System + other containers", but with `--no-mmap` a
    # single load puts tens of GB of weight copies in page cache (39.4 GiB measured on one
    # gpt-oss-120b load), so that segment grew for a reason its own label denied. None when it
    # can't be read; the meter then falls back to the old undifferentiated segment.
    cache_gb: float | None = None


class FreeRamInfo(BaseModel):
    """The residency free-RAM floor for the settings card: the EFFECTIVE fraction kept
    free (the operator override when set, else the config default), the config default
    itself (so the card can offer a 'revert to default' and label it), and whether an
    override is in force. A change re-budgets every subsequent local model load."""

    # Effective fraction kept free (0.15 = 15% headroom): `override` when set, else `default`.
    fraction: float
    # The JBRAIN_LOCAL_LLM_FREE_RAM_FRACTION config default — the value when nothing is stored.
    default: float
    # The operator's stored override, or null when the effective value is the config default.
    override: float | None


class JcodeModelChoice(BaseModel):
    id: str
    label: str


class JcodeModelInfo(BaseModel):
    """The code-mode (jcode) agent's model selector. The card is shown only when
    code mode is enabled; the dropdown offers installed, tool-capable local models
    (jcode is a tool-using agent on the on-box gateway)."""

    enabled: bool
    # The effective EXECUTOR model id the agent runs (grok's `[models] default`): the
    # stored override, else the config default.
    model: str
    # The JBRAIN_JCODE_MODEL config default — the value when no override is stored.
    default: str
    # The PLANNER selection (grok's `plan` subagent): a model id, or the "same" sentinel
    # meaning single-model (planner == executor, no separate model). The stored override
    # resolved against the config default; the card renders "Same as executor" for the
    # sentinel and marks `planner_default` as the suggested split model.
    planner: str
    # The JBRAIN_JCODE_PLANNER_MODEL config default — the split planner the card suggests
    # (gpt-oss-120b) and the value when nothing is stored.
    planner_default: str
    # The single-model sentinel value the planner select uses for its "Same as executor"
    # option — surfaced so the client and server agree on the one magic string.
    planner_same: str = JCODE_PLANNER_SAME
    options: list[JcodeModelChoice]


class LlmSettingsOut(BaseModel):
    providers: list[ProviderInfo]
    reasoning_efforts: list[str]
    reasoning_default: str
    tasks: list[TaskInfo]
    # Local hosting is off by default; the drawer shows the catalog either way so
    # an operator can see what they could provision (via the install/CLI path).
    local_hosting_enabled: bool
    local_models: list[LocalModelInfo]
    # Live host memory for the drawer meter; None when hosting is off or off-Linux.
    host_memory: HostMemory | None = None
    # Why llama-swap is serving flags that do not match the saved settings, or None when it is
    # up to date. The re-stamp happens once, right before a load, and it is best-effort — so
    # without this a failed write leaves a model quietly running at a window the screen says it
    # is not, with nothing on screen to say so.
    gateway_config_error: str | None = None
    # The residency free-RAM floor (headroom the evictor keeps free) — the card's current
    # value + config default. Always present; the screen renders its card only when hosting
    # is on (it's meaningless without a box to budget).
    free_ram: FreeRamInfo
    # The end-of-turn RESTORE switch. True (the default) = after a displacement, the box puts
    # the displaced models back once the turn ends. False = it stops, and models come back
    # only when a turn actually needs one. The owner's "nothing loads unless I ask" control
    # while diagnosing the box, reachable from the PWA because the owner has no terminal.
    auto_restore: bool = True
    # Code mode's model selector (the dropdown card). Always present; `enabled`
    # gates whether the screen renders it.
    jcode: JcodeModelInfo
    # The client-side ceiling on a local call, in seconds (`JBRAIN_LOCAL_LLM_TIMEOUT`).
    # REPORTED, not settable: it is env-only, so an operator cannot change it without a host
    # step. Surfaced because it is otherwise invisible and it masquerades as a hung model — a
    # cold prefill at a large window can exceed it, and the turn then fails as a client timeout
    # with nothing saying the model was still working. An investigator has to be able to rule
    # that in or out before spending a day on the gateway.
    local_llm_timeout_s: float | None = None
    # Per-engine reasoning levels, keyed by engine id — only engines whose sole model takes a
    # level (today just "gufo"). Set with PUT/DELETE /settings/llm/engine-effort/….
    engine_efforts: dict[str, EngineEffortOut] = {}


class TaskOverrideIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Validated against the live provider choices in update_llm_settings (an
    # unknown id 422s there) — the set is dynamic once local hosting is on.
    provider: str
    # Only reasoning-capable models (local gpt-oss/GLM/Qwen) carry an effort;
    # non-reasoning models legitimately omit it (the screen sends
    # just `{provider}`), and the handler drops it for them anyway. Required-here
    # would 422 every non-reasoning save before the handler runs.
    reasoning_effort: ReasoningEffort | None = None


class LlmSettingsPut(BaseModel):
    # A typo in a task id / provider / effort is a client bug, not forward-compat.
    model_config = ConfigDict(extra="forbid")

    tasks: dict[str, TaskOverrideIn]


def _remap_note(pick: str, runs: str, engine: engines.Engine) -> str | None:
    """The owner's sentence for a pick the active engine remaps, or None when it runs as is."""
    if runs == pick:
        return None
    if engine in local_catalog.SOLE_MODEL_ENGINES:
        return f"→ {engines.LABEL[engine]} (engine active)"
    # The pick names a sole-model engine's model while a roster engine serves.
    own = local_catalog.engine_of(pick.partition(":")[2] or pick)
    off = own if own != engine else engines.FLASH_NEXT
    return f"→ task default ({engines.LABEL[off]} is off)"


def _effective(
    settings: Settings,
    task: str,
    overrides: dict[str, dict[str, str]],
    engine: engines.Engine = engines.DEFAULT_ENGINE,
) -> TaskInfo:
    """The EFFECTIVE provider/effort for a task after merging stored overrides
    over the task default — the same precedence the router applies — plus the model it
    actually runs on with `engine` serving (the router's per-call remap)."""
    info = _picked(settings, task, overrides)
    default = llm_router.box_default_spec(settings)
    pick = _picked_spec(settings, task, overrides, default)
    runs = llm_router.spec_on_engine(pick, engine, default)
    note = _remap_note(pick, runs, engine)
    return info.model_copy(
        update={"effective_spec": runs, "remapped": note is not None, "remap_note": note}
    )


def _picked_spec(
    settings: Settings, task: str, overrides: dict[str, dict[str, str]], default: str
) -> str:
    entry = overrides.get(task) or {}
    spec = entry.get("spec")
    if spec is None and task != _PRIMARY_MODEL_TASK:
        agent_entry = overrides.get(_PRIMARY_MODEL_TASK) or {}
        spec = llm_router.follow_spec(task, agent_entry.get("spec") or default, settings)
    return spec or default


def _picked(settings: Settings, task: str, overrides: dict[str, dict[str, str]]) -> TaskInfo:
    """The pick itself (provider id + effort), as stored."""
    entry = overrides.get(task) or {}
    spec = entry.get("spec")
    if spec is None and task != _PRIMARY_MODEL_TASK:
        # A task with no override of its own FOLLOWS the primary chat model (agent.turn) at the
        # router (`LlmRouter._follows_primary`), so the screen shows THAT route, not the raw default
        # — otherwise it would claim the task runs somewhere it doesn't. An explicit override
        # (handled above) still wins. (Env pins aren't reflected here, the same simplification every
        # task has.)
        agent_entry = overrides.get(_PRIMARY_MODEL_TASK) or {}
        agent_spec = agent_entry.get("spec") or llm_router.box_default_spec(settings)
        spec = llm_router.follow_spec(task, agent_spec, settings)
    spec = spec or llm_router.box_default_spec(settings)
    provider_id = id_for_spec(settings, spec)
    # Off-menu spec (e.g. an env pin to a model the UI doesn't list): surface the
    # provider half so the screen shows something truthful rather than crashing.
    # Tolerate a malformed stored spec too — show it raw rather than 500.
    if provider_id is None:
        try:
            provider_label = _split_spec(task, spec)[0]
        except LlmError:
            provider_label = spec
        return TaskInfo(
            id=task, label=TASK_LABELS[task], provider=provider_label, reasoning_effort=None
        )
    # Effective effort for the screen: a stored override wins; else the task's bucket
    # default (high/medium/low); else the global fallback for a task with no bucket
    # (the vision tasks, which the router sends that same level).
    effort = (
        (entry.get("reasoning_effort") or TASK_REASONING_BUCKET.get(task) or REASONING_DEFAULT)
        if supports_reasoning(settings, provider_id)
        else None
    )
    return TaskInfo(id=task, label=TASK_LABELS[task], provider=provider_id, reasoning_effort=effort)


async def _snapshot(
    settings: Settings,
    store: SqlSettingsStore,
    ctx: SessionContext,
    gateway: LocalGatewayClient,
) -> LlmSettingsOut:
    overrides = await store.llm_task_overrides(ctx)
    windows = await store.llm_local_context_windows(ctx)
    slots = await store.llm_local_parallel_slots(ctx)
    image_floors = await store.llm_local_image_min_tokens(ctx)
    free_ram_override = await store.llm_local_free_ram_fraction(ctx)
    auto_restore = await store.llm_local_auto_restore(ctx)
    unavailable = set(await store.llm_local_unavailable(ctx))
    keep_loaded = await store.llm_local_keep_loaded(ctx)
    requested = set(await store.llm_local_provision_requested(ctx))
    removing = set(await store.llm_local_remove_requested(ctx))
    loaded = await _loaded_ids(settings, gateway)
    engine = await store.llm_local_engine_effective(ctx)
    switching = drain.closure_from(await store.llm_local_admission(ctx), time.time()) is not None
    return LlmSettingsOut(
        providers=[
            ProviderInfo(
                id=c.id,
                label=c.label,
                supports_reasoning=c.supports_reasoning,
                supports_vision=c.supports_vision,
            )
            for c in provider_choices(settings, engine)
        ],
        reasoning_efforts=list(REASONING_EFFORTS),
        reasoning_default=REASONING_DEFAULT,
        tasks=[
            _effective(settings, task, overrides, engine)
            for task in TASK_DEFAULTS
            if task not in _HIDDEN_TASKS
        ],
        local_hosting_enabled=settings.local_llm_enabled,
        local_models=[
            _local_model_info(
                settings,
                m,
                m.id in loaded,
                windows,
                slots,
                image_floors,
                m.id in unavailable,
                m.id in keep_loaded,
                m.id in requested,
                m.id in removing,
                engine=engine,
                switching=switching,
            )
            for m in local_catalog.CATALOG
            if local_catalog.listed(m)
        ],
        host_memory=_host_memory(settings),
        gateway_config_error=gateway_config_error(),
        free_ram=FreeRamInfo(
            fraction=free_ram_override
            if free_ram_override is not None
            else settings.local_llm_free_ram_fraction,
            default=settings.local_llm_free_ram_fraction,
            override=free_ram_override,
        ),
        auto_restore=auto_restore,
        jcode=await _jcode_info(settings, store, ctx, engine),
        local_llm_timeout_s=settings.local_llm_timeout,
        engine_efforts=await _engine_efforts_info(settings, store, ctx, overrides, engine),
    )


def _standard_effort(task: str, overrides: dict[str, dict[str, str]]) -> str | None:
    """The effort the router sends for `task` before any per-engine level — its stored Standard
    effort, else its bucket default (`_resolve_live`'s fold; medium is sent as no level)."""
    return (overrides.get(task) or {}).get("reasoning_effort") or TASK_REASONING_DEFAULTS.get(task)


async def _engine_efforts_info(
    settings: Settings,
    store: SqlSettingsStore,
    ctx: SessionContext,
    overrides: dict[str, dict[str, str]],
    active: engines.Engine,
) -> dict[str, EngineEffortOut]:
    stored = await store.llm_engine_efforts(ctx)
    sent_defaults = set(TASK_REASONING_DEFAULTS.values())
    out: dict[str, EngineEffortOut] = {}
    for engine in engines.ENGINES:
        levels = engine_effort.levels_for(engine)
        # An engine that cannot be switched to, or whose model is not installed, gets no card
        # unless it serves: its levels would set nothing the owner can see run.
        installed = any(
            m.id in (settings.local_models or []) for m in local_catalog.engine_models(engine)
        )
        if not levels or (engine != active and (engine not in engines.SELECTABLE or not installed)):
            continue
        tiers = [
            EngineEffortTierOut(
                id=tier,
                label=EFFORT_TIER_LABELS[tier],
                level=stored.level(engine, "tier", tier),
                # A bucket tier's own name is its level, except medium, which is sent as no
                # level at all (TASK_REASONING_DEFAULTS); vision has no bucket but a default.
                default=(
                    REASONING_DEFAULT
                    if tier == "vision"
                    else tier
                    if tier in sent_defaults
                    else None
                ),
            )
            for tier in EFFORT_TIERS
        ]
        tasks: list[EngineEffortTaskOut] = []
        for task in TASK_DEFAULTS:
            if task in _EFFORT_HIDDEN_TASKS:
                continue
            tier = task_tier(task)
            tier_level = stored.level(engine, "tier", tier) if tier is not None else None
            fallback = tier_level if tier_level is not None else _standard_effort(task, overrides)
            level = stored.level(engine, "task", task)
            runs = _effective(settings, task, overrides, active).effective_spec
            tasks.append(
                EngineEffortTaskOut(
                    id=task,
                    tier=tier,
                    label=TASK_LABELS[task] if task in _HIDDEN_TASKS else None,
                    level=level,
                    fallback=fallback,
                    fallback_source="tier" if tier_level is not None else "standard",
                    effective=level if level is not None else fallback,
                    applies=engine == active
                    and runs.partition(":")[0] == local_catalog.LOCAL_PROVIDER,
                )
            )
        # Code mode's roles have no Standard effort: with no row the proxy forwards whatever
        # level grok sent, so their fallback is the tier's, else none (`standard`).
        code_level = stored.level(engine, "tier", CODE_TIER)
        for task in CODE_TASKS:
            level = stored.level(engine, "task", task)
            tasks.append(
                EngineEffortTaskOut(
                    id=task,
                    tier=CODE_TIER,
                    label=CODE_TASK_LABELS[task],
                    level=level,
                    fallback=code_level,
                    fallback_source="tier" if code_level is not None else "standard",
                    effective=level if level is not None else code_level,
                    applies=engine == active and settings.jcode_enabled,
                )
            )
        out[engine] = EngineEffortOut(
            label=engines.LABEL[engine],
            model_label=sole.label if (sole := local_catalog.sole_model(engine)) else None,
            active=engine == active,
            levels=list(levels),
            model_default=engine_effort.model_default(engine),
            tiers=tiers,
            tasks=tasks,
            replay_reasoning=stored.replays(engine),
            replay_supported=engine_effort.replay_supported(engine),
        )
    return out


def _jcode_options(settings: Settings, engine: engines.Engine) -> list[JcodeModelChoice]:
    """Installed, tool-capable local models the jcode dropdown offers — jcode is a
    tool-using agent on the on-box gateway, so non-tool or uninstalled models are
    excluded. Empty when local hosting is off (nothing is installed to serve). Shares the
    one source of truth with the sandbox's grok `/model` list + the residency-aware proxy
    (jbrain.llm.local_catalog.jcode_models)."""
    return [
        JcodeModelChoice(id=m.id, label=m.label)
        for m in local_catalog.jcode_models(
            settings.local_llm_enabled, settings.local_models, engine
        )
    ]


async def _jcode_info(
    settings: Settings, store: SqlSettingsStore, ctx: SessionContext, engine: engines.Engine
) -> JcodeModelInfo:
    stored = await store.jcode_model(ctx)
    stored_planner = await store.jcode_planner_model(ctx)
    # The sentinel is preserved as-is (single-model); otherwise the stored override wins
    # and "" falls back to the config default — same rule as the executor.
    planner = (
        stored_planner
        if stored_planner == JCODE_PLANNER_SAME
        else (stored_planner or settings.jcode_planner_model)
    )
    return JcodeModelInfo(
        enabled=settings.jcode_enabled,
        # The stored override wins; "" falls back to the config default.
        model=stored or settings.jcode_model,
        default=settings.jcode_model,
        planner=planner,
        planner_default=settings.jcode_planner_model,
        options=_jcode_options(settings, engine),
    )


def _disk_gb(settings: Settings, model_id: str) -> float | None:
    """Measured weights size for a provisioned model, or None when hosting is off
    or the weights aren't on this box (the read is best-effort, like the meter)."""
    if not settings.local_llm_enabled:
        return None
    return local_weights.weights_size_gb(settings.local_models_dir, model_id)


def _download_gb(settings: Settings, model_id: str) -> float | None:
    """Bytes on disk for a model's dir (partial shards included), or None when
    hosting is off or nothing has been downloaded — the numerator of the live
    install-progress bar."""
    if not settings.local_llm_enabled:
        return None
    return local_weights.dir_size_gb(settings.local_models_dir, model_id)


def _host_memory(settings: Settings) -> HostMemory | None:
    """Live unified-memory reading — only when hosting is on (it drives the drawer
    meter); None off-Linux or when /proc/meminfo can't be read."""
    if not settings.local_llm_enabled:
        return None
    mem = read_memory_gb()
    if mem is None:
        return None
    total, used = mem
    return HostMemory(total_gb=total, used_gb=used, cache_gb=read_page_cache_gb())


SWITCHING_REASON = "The local engine is switching — load it once the switch finishes"


def _load_blocked(
    settings: Settings,
    m: local_catalog.LocalModel,
    *,
    enabled: bool,
    available: bool,
    engine: engines.Engine,
) -> str | None:
    """Why the Load button cannot work for `m` right now, or None. The engine sentence is
    `engines.blocked_reason`, the same text `gateway_load`'s 409 carries."""
    if not settings.local_llm_enabled:
        return "Local hosting is off"
    if not enabled:
        return "Not installed on this box — install it first"
    if not available:
        return "Turned off — switch Available on to load it"
    return local_catalog.load_blocked_reason(m, engine)


def _local_model_info(
    settings: Settings,
    m: local_catalog.LocalModel,
    loaded: bool,
    windows: dict[str, int],
    slots: dict[str, int],
    image_floors: dict[str, int],
    unavailable: bool,
    keep_loaded: bool,
    requested: bool,
    removing: bool,
    *,
    engine: engines.Engine = engines.DEFAULT_ENGINE,
    switching: bool = False,
) -> LocalModelInfo:
    enabled = settings.local_llm_enabled and m.id in settings.local_models
    # Effective-available: provisioned AND not toggled off by the operator.
    available = enabled and not unavailable
    blocked = _load_blocked(settings, m, enabled=enabled, available=available, engine=engine)
    if blocked is None and switching:
        blocked = SWITCHING_REASON
    # A pooled model serves its pool whatever window is saved, so a stale override (F2 stored
    # some for Flash-Next) is not reported as if it were in force.
    disk_gb = _disk_gb(settings, m.id)
    override = None if m.kv_pool is not None else windows.get(m.id)
    effective_window = override if override is not None else m.context_window
    # A pooled model's saved window is its pool size; footprint_gb resolves it the same way.
    pool = local_catalog.effective_pool(m, windows)
    if pool is not None:
        effective_window = pool.n_ctx
    # What the gateway will REALLY serve: a speculative model is pinned to one slot whatever
    # override is stored, so the drawer shows the served value rather than a saved one the
    # engine ignores (and sizes its KV bar off the same number).
    n_slots = m.served_slots(slots)
    # Derive from footprint_gb rather than re-deriving the KV formula here. The two drifted
    # the moment `kv_full_history` landed: footprint_gb doubled gpt-oss's KV for `--swa-full`
    # and this line did not, so the eviction budget was right while the meter the owner reads
    # under-reported that model by 9 GB — the exact dishonesty the doubling exists to prevent.
    # `disk_gb=0` strips the weights term, leaving the KV this field is meant to report.
    kv_gb = round(local_catalog.footprint_gb(m, effective_window, disk_gb=0.0, slots=n_slots), 2)
    return LocalModelInfo(
        id=m.id,
        label=m.label,
        enabled=enabled,
        available=available,
        # Queued only while not yet provisioned — once an install completes the model
        # is enabled, so it leaves the "available to install" list on its own.
        queued=requested and not enabled,
        # The mirror: queued for uninstall only while still provisioned — once the
        # update drops it from LOCAL_MODELS it stops being enabled, so the flag
        # clears on its own.
        remove_queued=removing and enabled,
        loaded=loaded,
        supports_vision=m.supports_vision,
        supports_tools=m.supports_tools,
        supports_reasoning=m.supports_reasoning,
        tiers=list(m.tiers),
        quant=m.quant_label,
        size_gb=m.size_gb,
        disk_gb=disk_gb,
        download_gb=_download_gb(settings, m.id),
        own_size_gb=local_catalog.own_size_gb(m),
        resident_weights_gb=round(local_catalog.resident_weights_gb(m, disk_gb), 2),
        note=m.note,
        context_window=m.context_window,
        max_context_window=m.max_context_window,
        context_window_override=override,
        kv_gb=kv_gb,
        parallel_slots=n_slots,
        slots_drop_disk_cache=bool(m.recurrent and m.is_mtp_speculative),
        parallel_slots_max=slots_max(m),
        default_slots=m.default_slots,
        kv_pool=_kv_pool_out(pool, m.served_model),
        engine=m.engine,
        loadable_now=blocked is None,
        blocked_reason=blocked,
        keep_loaded=keep_loaded,
        # Only meaningful with a projector: a floor on a text-only entry would never be read,
        # so the drawer gets None and renders no control rather than a dead one.
        # The override wins; otherwise the catalog's own field. Both None on a text-only entry,
        # so the drawer renders no control rather than a dead one.
        image_min_tokens=image_floors.get(m.id) or m.image_min_tokens,
        image_min_tokens_default=m.image_min_tokens,
        kv_type=local_catalog.kv_type(m) or None,
        kv_types=list(m.kv_types),
    )


def _require_provisioned(settings: Settings, model_id: str) -> local_catalog.LocalModel:
    """The catalog model for `model_id`, or raise: 409 when hosting is off, 404 when
    the id isn't a provisioned catalog model. The gate for every per-model action."""
    if not settings.local_llm_enabled:
        raise HTTPException(status_code=409, detail="local hosting is not enabled")
    model = local_catalog.get(model_id)
    if model is None or model_id not in settings.local_models:
        raise HTTPException(status_code=404, detail=f"unknown or unprovisioned model: {model_id}")
    return model


def _require_installable(settings: Settings, model_id: str) -> local_catalog.LocalModel:
    """The catalog model for `model_id` when it can be queued for install, or raise:
    409 when hosting is off (the gateway/GPU env is a one-time host setup the PWA
    can't bootstrap), 404 for an id outside the catalog, 409 when it is already
    provisioned (enabled). The gate for the install-queue endpoints."""
    if not settings.local_llm_enabled:
        raise HTTPException(status_code=409, detail="local hosting is not enabled")
    model = local_catalog.get(model_id)
    if model is None:
        raise HTTPException(status_code=404, detail=f"unknown model: {model_id}")
    if model_id in settings.local_models:
        raise HTTPException(status_code=409, detail=f"already provisioned: {model_id}")
    if not local_catalog.listed(model):
        users = ", ".join(m.id for m in local_catalog.CATALOG if m.weights_from == model_id)
        raise HTTPException(
            status_code=409,
            detail=f"{model_id} is a weights base, installed with {users or 'nothing'}",
        )
    return model


def _require_uninstallable(settings: Settings, model_id: str) -> local_catalog.LocalModel:
    """The catalog model for `model_id` when it can be queued for uninstall, or raise:
    409 when hosting is off, 404 for an id outside the catalog, 409 when it has NOTHING
    to remove (neither enabled nor weights on disk). The gate for the uninstall-queue
    endpoints — the mirror of _require_installable.

    Weights-on-disk counts even when the model is NOT enabled: a model dropped from
    LOCAL_MODELS (e.g. an alt the sync's roster recompute disabled) leaves its weights
    orphaned on disk with no other way to reclaim them, so the drawer must be able to
    queue their removal. The sync prunes any id in the remove queue regardless of the
    roster."""
    if not settings.local_llm_enabled:
        raise HTTPException(status_code=409, detail="local hosting is not enabled")
    model = local_catalog.get(model_id)
    if model is None:
        raise HTTPException(status_code=404, detail=f"unknown model: {model_id}")
    on_disk = _disk_gb(settings, model_id) is not None
    if model_id not in settings.local_models and not on_disk:
        raise HTTPException(status_code=409, detail=f"nothing to remove: {model_id}")
    return model


async def _saved_override_maps(
    store: SqlSettingsStore, ctx: SessionContext
) -> tuple[dict[str, int], dict[str, int], dict[str, list[str]], dict[str, int]]:
    """Every per-model override the served config depends on, loaded together.

    A helper rather than four ad-hoc reads because forgetting one is silent and costs a real
    investigation: a regenerate that omits an override kind re-stamps that flag away, the model
    reloads without it, and nothing reports the difference. Every one of these maps had at least
    one call site that dropped it — image floors were reset by the window, slot and flag setters
    AND by the boot reconcile; extra args were reset by the slot setter and the boot reconcile.
    Loading them as a set means a NEW override kind is added here once, not in five places."""
    return (
        await store.llm_local_context_windows(ctx),
        await store.llm_local_parallel_slots(ctx),
        await store.llm_local_extra_args(ctx),
        await store.llm_local_image_min_tokens(ctx),
    )


def _changed_entries(before: str | None, after: str | None) -> list[str]:
    """The served-model names whose rendered entry differs between two configs, or a marker
    when the shape is unreadable. Names only — the commands carry absolute weight paths and a
    log line is not the place for them; the name is what says where to look."""
    if before is None or after is None:
        return ["<absent>"]
    if before == after:
        return []
    try:
        top_a, top_b = yaml.safe_load(before), yaml.safe_load(after)
    except yaml.YAMLError:
        return ["<unparseable>"]
    # A top level that is not a mapping cannot be indexed, and `.get` on a list raises
    # AttributeError rather than YAMLError — which would take down the load this is only
    # supposed to describe.
    if not isinstance(top_a, dict) or not isinstance(top_b, dict):
        return ["<unexpected-shape>"]
    a, b = top_a.get("models") or {}, top_b.get("models") or {}
    if not isinstance(a, dict) or not isinstance(b, dict):
        return ["<unexpected-shape>"]
    changed = [n for n in sorted(set(a) | set(b)) if a.get(n) != b.get(n)]
    # The texts differ (checked above) but no entry does: a header or group change, which
    # costs the resident set exactly as much and would otherwise log as "nothing happened"
    # beside an eviction that plainly did.
    return changed or ["<outside-models>"]


# One re-stamp at a time in this process. The api's own loads and the worker's (which asks over
# `/internal/llm/regen-gateway-config`, jbrain.llm.gateway_regen) both come through here, and
# two interleaved re-stamps could each see "changed", each sleep the settle, and still let one
# caller's load start inside the other's reload — the very race the settle exists to close.
_REGEN_LOCK = asyncio.Lock()


async def regen_gateway_config(settings: Settings, store: SqlSettingsStore) -> None:
    """Re-stamp llama-swap.yaml from the saved overrides, serialized by `_REGEN_LOCK`."""
    async with _REGEN_LOCK:
        await _regen_gateway_config(settings, store)


async def _regen_gateway_config(settings: Settings, store: SqlSettingsStore) -> None:
    """Re-stamp llama-swap.yaml from the saved overrides. Called by the gateway client
    IMMEDIATELY BEFORE A LOAD, not by the settings PUTs that change those overrides — the
    api's client directly, the worker's through the internal route (main.py, worker.py). The
    worker's was missing: its loads served the stale file, so an override reached the model
    only when the api happened to load it.

    Rewriting that file makes llama-swap reload, and its reload calls `old.Shutdown()`, which
    kills EVERY running llama-server — not only the model being edited. Doing it on the PUT
    therefore charged an unrelated resident model for someone changing a dropdown, and did it
    silently: the kill is inside llama-swap, so nothing writes a `box_events` row.

    Safe to defer because the PWA only lets a model's flags be edited while it is NOT resident
    (`editable = !m.loaded`) — at edit time there is no process to update. `llama_swap_config
    .write` compares content, so when nothing changed this writes nothing and no reload fires.

    Best-effort by contract: the settings are already persisted, so a failure here only delays
    the gateway catching up and must never fail the load that called it."""
    windows, slots, extra, floors = await _saved_override_maps(store, queue.SYSTEM_CTX)
    # The ACTIVE engine's file only: it is the gateway about to load. The other engine's file
    # is re-stamped by the deploy CLI and by whatever starts that engine.
    engine = await store.llm_local_engine_effective(queue.SYSTEM_CTX)
    # Read and passed explicitly, not left to the process-global: another request's settings
    # read can re-stamp that with an older value inside this coroutine's awaits, and the file
    # would then name a different model from the one about to load.
    flash = await store.llm_local_flash_model(queue.SYSTEM_CTX)
    gufo = await store.llm_local_gufo_model(queue.SYSTEM_CTX)
    path = Path(settings.local_models_dir or ".") / engines.CONFIG_FILE[engine]
    before_text = path.read_text() if path.exists() else None
    _try_regenerate(
        settings,
        windows,
        slots,
        extra,
        floors,
        engine=engine,
        flash_model=flash,
        gufo_model=gufo,
    )
    after_text = path.read_text() if path.exists() else None

    if before_text != after_text:
        # WHICH MODEL'S LINE MOVED, because without this the eviction is reported against the
        # wrong model. `_narrate_reload_casualties` names the model that happened to be
        # LOADING — it has nothing else to name — so a change to some other entry is recorded
        # as "changed settings for <whatever was loading>". Observed on the box 2026-09-22:
        # every load of qwen3.5-4b re-stamped and took gpt-oss-120b (59 GB, a 47 s reload)
        # with it, reported as the 4b's settings changing, and the 4b's settings had not
        # changed. A re-stamp that cannot say what it re-stamped cannot be fixed, only
        # re-observed.
        log.warning(
            "llm_settings.gateway_config_changed",
            changed=_changed_entries(before_text, after_text),
            bytes_before=len(before_text or ""),
            bytes_after=len(after_text or ""),
        )
        # The file CHANGED, so llama-swap is about to reload — and its reload kills every
        # running llama-server. Wait for that to land BEFORE the caller starts its load,
        # otherwise the reload arrives ~2 s later and kills the model that just came up.
        #
        # MEASURED on the box, and the reason this wait exists: without it the gateway log
        # reads `<gpt-oss-120b> Health check passed` / `<qwen3-vl-30b-a3b-q4> Health check
        # passed` / `reloading configuration` — the load succeeds and is then silently killed
        # by its own config change, taking the bystander with it. The first version of this
        # deferral had exactly that race.
        #
        # A sleep rather than a readiness probe because llama-swap exposes no "reload done"
        # signal a client can poll: `/running` answers throughout, and the new server is swapped
        # in before the old one is shut down. The watcher polls on a 2 s interval, so this is
        # that plus margin — paid only when a setting actually changed, which is rare.
        await asyncio.sleep(_GATEWAY_RELOAD_SETTLE_S)

    if (err := gateway_config_error()) is not None:
        # The load still proceeds — the model starts, just not at the settings the meter shows.
        # Loud on both surfaces because this path gets ONE attempt per load, where the old
        # per-PUT regen was retried on the operator's next edit.
        with contextlib.suppress(Exception):  # noqa: BLE001 — narration must not fail a load
            await box_events.record(
                box_events.GATEWAY_CONFIG_STALE,
                engines.CONFIG_FILE[engine],
                detail=f"the gateway is serving stale flags: {err}",
                status="failed",
            )


# The last gateway-config re-stamp failure, or None when the most recent attempt succeeded.
#
# Module state on purpose: the failure happens during a LOAD (llm.local_gateway._config_regen),
# in a different request from the settings PUT that caused it and possibly in the worker
# process, so there is no response to attach it to. The settings screen reads it back through
# `_snapshot` and says so, instead of the operator discovering months later that a model has
# been serving a window they thought they changed.
_last_regen_error: str | None = None

# How long to let llama-swap pick up a changed config before the caller's load starts.
#
# Sized against llama-swap's reload(), which does its work in this order:
#
#     activeSrv = newSrv        <- the SWAP
#     old.Shutdown(30s)         <- the old llama-servers are killed here
#
# Only the window before the swap can hurt us: a load that starts after it is served by the new
# server and cannot be killed by that reload. That window is the watcher's poll interval (2 s,
# `watching configuration for changes (poll-based, 2s interval)`) plus a LoadConfig and a
# server.New() — neither of which loads a model. So 4 s is the 2 s poll with margin, NOT a guess
# against the 30 s shutdown budget: that budget is spent after the swap, on processes the load no
# longer races. Undershooting means the reload lands on the freshly loaded model and kills it.
#
# What the wait does NOT cover, deliberately: the old llama-servers can still be dying while the
# new load starts, so both can hold GTT briefly. That inflates the gpu_guard baseline sampled
# just after this, which errs toward refusing a load — the safe direction on a box that freezes
# when GTT is exhausted.
_GATEWAY_RELOAD_SETTLE_S = 4.0


def _try_regenerate(
    settings: Settings,
    windows: dict[str, int],
    slots: dict[str, int],
    extra: dict[str, list[str]] | None = None,
    image_min_tokens: dict[str, int] | None = None,
    *,
    engine: engines.Engine,
    flash_model: str | None = None,
    gufo_model: str | None = None,
) -> None:
    """Re-stamp `engine`'s llama-swap config with the current per-model windows AND slot counts
    so the gateway (run with --watch-config) reloads at the configured `-c`/`-np`. Every model is a
    non-swapping group member regardless of staging (the app is the sole evictor), so this is
    driven only by window/slot edits. Best-effort: the settings are already persisted (so the
    meter is correct), and the weights dir may not be writable/complete in every deploy — a
    regen failure only delays the gateway catching up, it must never fail the edit."""
    try:
        manifest = [asdict(m) for m in local_catalog.selected(settings.local_models)]
        rejected: dict[str, str] = {}
        llama_swap_config.write(
            settings.local_models_dir,
            manifest,
            windows=windows,
            slots=slots,
            extra_args=extra,
            image_min_tokens=image_min_tokens,
            engine=engine,
            rejected=rejected,
            flash_model=flash_model,
            gufo_model=gufo_model,
        )
        # Written, but a model's stored flags were dropped: say which and why on the settings
        # screen (and in the log), rather than letting it serve without them silently.
        if rejected:
            log.warning("llm_settings.gateway_extra_args_dropped", rejected=rejected)
        _set_regen_error("; ".join(rejected.values()) or None)
    except Exception as exc:  # noqa: BLE001 — best-effort; the override is saved either way
        _set_regen_error(str(exc))
        log.warning("llm_settings.gateway_config_regen_failed", error=str(exc))


def _set_regen_error(error: str | None) -> None:
    global _last_regen_error  # noqa: PLW0603 — see `_last_regen_error` for why it is module state
    _last_regen_error = error


def gateway_config_error() -> str | None:
    """Why llama-swap is serving flags that do not match the saved settings, or None when it
    is up to date. Read by `_snapshot` for the settings screen."""
    return _last_regen_error


async def _unload_for_pool_resize(
    gateway: LocalGatewayClient,
    model: local_catalog.LocalModel,
    revert: Callable[[], Awaitable[object]],
    serving: str,
    *,
    because: str = "its memory pool was resized — it reloads at the new size",
) -> None:
    """Unload a resident pooled model whose saved pool shape just changed, or undo the change.

    Unlike `_unload_if_loaded` this cannot be best-effort. A unified pool allocates its cells
    at load, so a model left resident keeps serving the OLD shape while every budget reader
    (residency, the load charge, the pool guard) prices the new one — 14 GiB wrong in either
    direction between 512k and 1M. So a failed unload runs `revert` (restoring the previous
    stored value) and says so, rather than leaving the settings describing a pool the box is not
    serving. `serving` names what it stays at, in the owner's words."""
    try:
        # The strict read: `running()` turns a failed read into "nothing loaded", which would
        # save the new shape over a resident model still serving the old one.
        states = await gateway.running_states()
        if states is None:
            raise LocalGatewayError("the gateway's loaded-model list could not be read")
        if model.served_model not in states:
            return
        with box_events.because(because):
            await gateway.unload(model.served_model)
    except LocalGatewayError as exc:
        await revert()
        log.warning("llm_settings.pool_resize_unload_failed", model=model.id, error=str(exc))
        raise HTTPException(
            status_code=502,
            detail=(
                f"{model.label} is loaded and could not be unloaded to resize its pool ({exc}), "
                f"so it stays at {serving}. Unload it, then set it again."
            ),
        ) from exc


async def _unload_if_loaded(
    settings: Settings, gateway: LocalGatewayClient, model: local_catalog.LocalModel
) -> None:
    """Evict `model` if resident so its next request reloads at the new `-c` (a
    running llama-server can't resize its KV cache live). Best-effort: a gateway
    that's down just means the stale process lingers until it's next swapped."""
    try:
        if model.served_model in await gateway.running():
            with box_events.because("its context window changed — it reloads at the new size"):
                await gateway.unload(model.served_model)
    except LocalGatewayError as exc:
        log.warning("llm_settings.reload_unload_failed", model=model.id, error=str(exc))


async def reconcile_gateway_config(
    models_dir: str,
    manifest: Sequence[Mapping[str, object]],
    *,
    windows: Mapping[str, int],
    slots: Mapping[str, int],
    gateway: LocalGateway,
    extra_args: Mapping[str, Sequence[str]] | None = None,
    image_min_tokens: Mapping[str, int] | None = None,
    engine: engines.Engine = engines.DEFAULT_ENGINE,
    flash_model: str | None = None,
    gufo_model: str | None = None,
) -> bool:
    """Re-stamp llama-swap.yaml with the operator's SAVED per-model overrides — context window,
    `-np` slots, extra launch flags and the image floor — and
    ONLY if the served config actually changed, evict any resident local model so its next
    request reloads at the corrected `-c`. Returns True when it re-stamped, False on a no-op.

    Why this exists: the DEPLOY re-stamp (`deploy/local-models-sync.sh` step 5 →
    `python -m jbrain.llm.llama_swap_config`) regenerates the config from the BASE catalog manifest
    and passes NO overrides, so a model whose saved window exceeds its catalog default (Nemotron 3.5
    Lightning at 500k over a 32k base) is silently reset to that base on every deploy — and the
    agent's own system+tools prefix (~33k tokens) then overflows every turn ('ran out of context').
    The runtime settings path (`_try_regenerate`) DOES apply the overrides; this reconciles them
    back at boot so a deploy self-heals. Idempotent: when the on-disk config already matches the
    saved overrides it is a no-op and nothing is evicted, so a plain restart keeps its warm model.
    ALL FOUR override kinds have to come in here, not just the window. This rendered with
    windows+slots only, so `desired` could never match an on-disk config that carried an operator
    flag or a raised image floor: every boot re-stamped both of them AWAY and then evicted every
    resident model to "correct" a config that had just been made wrong. A launch-flag experiment
    therefore silently reverted on the next restart, which is worse than not having the knob —
    the flag reads as ineffective rather than absent, and the measurement taken after it is a lie.

    Best-effort — a render/glob miss or a down gateway is logged, never raised into boot.

    Reconciles `engine`'s file and evicts only that engine's models: the running gateway is
    the active engine's, and the other engine's names cannot be resident on it. `flash_model`
    is the stored Pooled-engine selection, passed explicitly (see `_regen_gateway_config`)."""
    rejected: dict[str, str] = {}
    try:
        desired = llama_swap_config.render(
            list(manifest),
            models_dir,
            windows=windows,
            slots=slots,
            extra_args=extra_args,
            image_min_tokens=image_min_tokens,
            engine=engine,
            rejected=rejected,
            flash_model=flash_model,
            gufo_model=gufo_model,
        )
    except Exception as exc:  # noqa: BLE001 — a missing weight/glob must never fail boot
        log.warning("llm_settings.gateway_reconcile_render_failed", error=str(exc))
        return False
    if rejected:
        log.warning("llm_settings.gateway_extra_args_dropped", rejected=rejected)
        _set_regen_error("; ".join(rejected.values()))
    path = Path(models_dir) / engines.CONFIG_FILE[engine]
    with contextlib.suppress(OSError):
        if path.read_text() == desired:
            return False  # already correct — the common case; leave any resident model warm
    llama_swap_config.write(
        models_dir,
        list(manifest),
        windows=windows,
        slots=slots,
        extra_args=extra_args,
        image_min_tokens=image_min_tokens,
        engine=engine,
        flash_model=flash_model,
        gufo_model=gufo_model,
    )
    log.info("llm_settings.gateway_config_reconciled")
    # The served `-c` changed under a possibly-resident gateway (an app restart with the gateway
    # still up, or a deploy race): evict resident local models so their next request reloads at the
    # corrected window (a running llama-server can't resize its KV cache live). On a fresh
    # post-deploy boot nothing is resident yet, so this loop is a no-op there.
    try:
        running = await gateway.running()
    except LocalGatewayError:
        return True
    served = {str(m["served_model"]) for m in engines.models_for(engine, manifest)}
    for name in sorted(running & served):
        with (
            contextlib.suppress(LocalGatewayError),
            box_events.because("the gateway config changed — it reloads with the new flags"),
        ):
            await gateway.unload(name)
    return True


async def reconcile_gateway_windows_on_boot(
    settings: Settings,
    store: SqlSettingsStore,
    gateway: LocalGateway,
    ctx: SessionContext,
) -> bool:
    """Boot hook: load the saved window/slot overrides and reconcile the gateway config against
    them (see `reconcile_gateway_config`). Inert when local hosting is off. Best-effort — a settings
    read hiccup or missing weights simply skips the reconcile rather than blocking startup."""
    if not settings.local_llm_enabled:
        return False
    try:
        windows, slots, extra, floors = await _saved_override_maps(store, ctx)
        manifest = [asdict(m) for m in local_catalog.selected(settings.local_models)]
        engine = await store.llm_local_engine_effective(ctx)
        flash = await store.llm_local_flash_model(ctx)
        gufo = await store.llm_local_gufo_model(ctx)
    except Exception as exc:  # noqa: BLE001 — never fail boot on a reconcile-setup hiccup
        log.warning("llm_settings.gateway_reconcile_load_failed", error=str(exc))
        return False
    return await reconcile_gateway_config(
        settings.local_models_dir,
        manifest,
        windows=windows,
        slots=slots,
        gateway=gateway,
        extra_args=extra,
        image_min_tokens=floors,
        engine=engine,
        flash_model=flash,
        gufo_model=gufo,
    )


@router.get("/settings/llm")
async def read_llm_settings(
    principal: PrincipalDep,
    settings: SettingsDep,
    store: SettingsStoreDep,
    gateway: LocalGatewayDep,
) -> LlmSettingsOut:
    return await _snapshot(settings, store, ctx_for(principal), gateway)


class JcodeModelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # "" reverts to the JBRAIN_JCODE_MODEL default; any other value must be an
    # installed, tool-capable local model id (validated server-side below).
    model: str


@router.put("/settings/llm/jcode-model")
async def set_jcode_model(
    body: JcodeModelIn,
    principal: PrincipalDep,
    settings: SettingsDep,
    store: SettingsStoreDep,
    gateway: LocalGatewayDep,
) -> LlmSettingsOut:
    """Choose the model the code-mode (jcode) agent runs. "" reverts to the config
    default; any other value must be an installed, tool-capable local model (422
    otherwise) — the same set the dropdown shows. New jcode sessions pick up the
    change; an in-flight session keeps the model it started with."""
    ctx = ctx_for(principal)
    valid = {c.id for c in _jcode_options(settings, await store.llm_local_engine_effective(ctx))}
    if body.model and body.model not in valid:
        raise HTTPException(
            status_code=422, detail="model must be an installed, tool-capable local model"
        )
    await store.set_jcode_model(ctx, body.model)
    return await _snapshot(settings, store, ctx, gateway)


class JcodePlannerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # "" reverts to the JBRAIN_JCODE_PLANNER_MODEL default; the "same" sentinel means
    # single-model (planner == executor); any other value must be an installed,
    # tool-capable local model id (validated server-side below).
    planner: str


@router.put("/settings/llm/jcode-planner")
async def set_jcode_planner(
    body: JcodePlannerIn,
    principal: PrincipalDep,
    settings: SettingsDep,
    store: SettingsStoreDep,
    gateway: LocalGatewayDep,
) -> LlmSettingsOut:
    """Choose the PLANNER model for code mode's grok `plan` subagent. "" reverts to the
    config default (the split planner); "same" collapses the card to a single model (the
    executor plans too); any other value must be an installed, tool-capable local model
    (422 otherwise) — the same set the executor dropdown shows. New jcode sessions pick up
    the change; an in-flight session keeps the planner it started with."""
    ctx = ctx_for(principal)
    valid = {c.id for c in _jcode_options(settings, await store.llm_local_engine_effective(ctx))}
    if body.planner and body.planner != JCODE_PLANNER_SAME and body.planner not in valid:
        raise HTTPException(
            status_code=422,
            detail="planner must be an installed, tool-capable local model or 'same'",
        )
    await store.set_jcode_planner_model(ctx, body.planner)
    return await _snapshot(settings, store, ctx, gateway)


@router.post("/settings/llm/local-models/{model_id}/unload")
async def unload_local_model(
    model_id: str,
    principal: PrincipalDep,
    settings: SettingsDep,
    gateway: LocalGatewayDep,
) -> LoadedModelsOut:
    """Evict one resident model from the gateway's memory. 404 for a model that
    isn't a provisioned catalog id; 409 when hosting is off; 502 if the gateway
    rejects or can't be reached."""
    return await gateway_unload(model_id, settings, gateway)


@router.post("/settings/llm/local-models/{model_id}/load")
async def load_local_model(
    model_id: str,
    request: Request,
    principal: PrincipalDep,
    settings: SettingsDep,
    gateway: LocalGatewayDep,
    residency: ResidencyDep,
    registry: AgentRegistryDep,
    store: SettingsStoreDep,
) -> LoadedModelsOut:
    """Make the gateway load one model into memory (the settings screen's stage → Load).
    First frees room the deliberate way — evict the fewest, biggest resident models to hold
    the free-RAM floor, WITHOUT scheduling them for restore (a manual load is a steady-state
    change, not a transient displacement) — then warms the model. The eviction is exactly
    what the stage preview (plan-load) showed. A model that can't fit the box even after
    evicting everything is REFUSED with a 409 (loading it would OOM-crash the box) — nothing
    is evicted in that case. 404 for an unprovisioned id; 409 when hosting is off or the
    model can't fit; 502 if the gateway rejects or can't be reached."""
    return await gateway_load(
        model_id,
        settings,
        gateway,
        residency=residency,
        registry=registry,
        settings_store=store,
        kv_prefix=getattr(request.app.state, "kv_prefix", None),
        ctx=ctx_for(principal),
    )


class ContextWindowIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # null clears the override (revert to the catalog default); else 1..native-max.
    context_window: int | None = None


@router.put("/settings/llm/local-models/{model_id}/context-window")
async def set_local_context_window(
    model_id: str,
    body: ContextWindowIn,
    principal: PrincipalDep,
    settings: SettingsDep,
    store: SettingsStoreDep,
    gateway: LocalGatewayDep,
) -> LlmSettingsOut:
    """Set (or clear, with null) one model's context window. 409 when hosting is
    off; 404 for an unprovisioned id; 422 for a window outside 1..native-max (the
    model's full architectural window, not the conservative served default).
    Persists the override (so the meter updates at once), re-stamps the gateway
    config, and unloads the model if resident so its next request reloads at the
    new `-c` — a running process can't resize its KV cache live."""
    return await set_local_context_window_value(
        model_id, body.context_window, settings, store, ctx_for(principal), gateway
    )


async def set_local_context_window_value(
    model_id: str,
    window: int | None,
    settings: Settings,
    store: SqlSettingsStore,
    ctx: SessionContext,
    gateway: LocalGatewayClient,
) -> LlmSettingsOut:
    """The window edit itself, shared by the owner screen and the debug console — so the two
    surfaces cannot drift on validation, regeneration or eviction."""
    model = _require_provisioned(settings, model_id)
    pool = model.kv_pool
    if pool is not None:
        # A pooled model's window override IS its pool size (`local_catalog.effective_pool`):
        # one of the pool's sizes (`KvPool.sizes`), chosen without a release. Anything else is the
        # per-sequence window, which the pool fixes.
        if window not in (None, model.context_window, *pool.sizes):
            raise HTTPException(status_code=409, detail=_pool_fixed_reason(model, pool, "window"))
        stored = (await store.llm_local_context_windows(ctx)).get(model_id)
        before = pool.resized(stored)
        # Only a non-default size is stored, so null, the per-sequence window and the default
        # size all clear the row — a stale pre-pool override included.
        saved = window if window in pool.sizes and window != pool.n_ctx else None
        await store.set_llm_local_context_window(ctx, model_id=model_id, window=saved)
        if before.n_ctx != pool.resized(saved).n_ctx:

            async def revert() -> None:
                await store.set_llm_local_context_window(ctx, model_id=model_id, window=stored)

            await _unload_for_pool_resize(gateway, model, revert, f"{before.n_ctx:,} tokens")
        return await _snapshot(settings, store, ctx, gateway)
    ceiling = model.max_context_window
    if window is not None and not (1 <= window <= ceiling):
        raise HTTPException(status_code=422, detail=f"context window must be 1..{ceiling}")
    await store.set_llm_local_context_window(ctx, model_id=model_id, window=window)
    await _unload_if_loaded(settings, gateway, model)
    return await _snapshot(settings, store, ctx, gateway)


class KvTypeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # null clears the override (back to the entry's default type).
    kv_type: str | None = None


@router.put("/settings/llm/local-models/{model_id}/kv-type")
async def set_local_kv_type(
    model_id: str,
    body: KvTypeIn,
    principal: PrincipalDep,
    settings: SettingsDep,
    store: SettingsStoreDep,
    gateway: LocalGatewayDep,
) -> LlmSettingsOut:
    """Set (or clear, with null) one model's K/V cache type, on an entry that offers a choice
    (Gufo's q8_0, f16 or a q8 type on trial). 409 when hosting is off, 404 for an unprovisioned
    id, 422 for an entry with a fixed type or a type it does not offer. The pool's price
    follows it, so a resident model is unloaded (or the change undone) exactly as a pool
    resize is."""
    return await set_local_kv_type_value(
        model_id, body.kv_type, settings, store, ctx_for(principal), gateway
    )


async def set_local_kv_type_value(
    model_id: str,
    kv_type: str | None,
    settings: Settings,
    store: SqlSettingsStore,
    ctx: SessionContext,
    gateway: LocalGatewayClient,
) -> LlmSettingsOut:
    """The K/V type edit, shared by the owner screen and the debug console."""
    model = _require_provisioned(settings, model_id)
    if not model.kv_types:
        raise HTTPException(status_code=422, detail=f"{model.label} has a fixed K/V cache type")
    if kv_type is not None and kv_type not in model.kv_types:
        raise HTTPException(
            status_code=422, detail=f"K/V type must be one of {', '.join(model.kv_types)}"
        )
    stored = (await store.llm_local_kv_types(ctx)).get(model_id)
    before = local_catalog.kv_type(model, {model_id: stored} if stored else {})
    # Only a non-default type is stored, so null and the default both clear the row.
    saved = None if kv_type in (None, model.default_kv_type) else kv_type
    await store.set_llm_local_kv_type(ctx, model_id=model_id, kv_type=saved)
    if before != local_catalog.kv_type(model, {model_id: saved} if saved else {}):

        async def revert() -> None:
            await store.set_llm_local_kv_type(ctx, model_id=model_id, kv_type=stored)

        await _unload_for_pool_resize(
            gateway,
            model,
            revert,
            f"{before} K/V",
            because="its K/V cache type changed — it reloads with the new type",
        )
    return await _snapshot(settings, store, ctx, gateway)


class CacheRamIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # GiB of RAM prompt cache, 0 for off; null clears the override (back to the default).
    gb: int | None = None


@router.put("/settings/llm/local-models/{model_id}/cache-ram")
async def set_local_cache_ram(
    model_id: str,
    body: CacheRamIn,
    principal: PrincipalDep,
    settings: SettingsDep,
    store: SettingsStoreDep,
    gateway: LocalGatewayDep,
) -> LlmSettingsOut:
    """Set (or clear, with null) how much memory one model keeps for chat checkpoints, on an
    entry that offers a choice (Gufo's Qwen4). 409 when hosting is off, 404 for an unprovisioned
    id, 422 for an entry with a fixed size or a size it does not offer. It is part of the launch
    line, so a resident model is unloaded (or the change undone) as a K/V change's is."""
    return await set_local_cache_ram_value(
        model_id, body.gb, settings, store, ctx_for(principal), gateway
    )


async def set_local_cache_ram_value(
    model_id: str,
    gb: int | None,
    settings: Settings,
    store: SqlSettingsStore,
    ctx: SessionContext,
    gateway: LocalGatewayClient,
) -> LlmSettingsOut:
    """The RAM cache edit, shared by the owner screen and the debug console."""
    model = _require_provisioned(settings, model_id)
    if not model.cache_ram_choices:
        raise HTTPException(status_code=422, detail=f"{model.label} has a fixed RAM cache")
    if gb is not None and gb not in model.cache_ram_choices:
        sizes = ", ".join(str(c) for c in model.cache_ram_choices)
        raise HTTPException(status_code=422, detail=f"RAM cache must be one of {sizes} (GiB)")
    stored = (await store.llm_local_cache_ram(ctx)).get(model_id)
    before = local_catalog.served_cache_ram_gb(model, {} if stored is None else {model_id: stored})
    # Only a non-default size is stored, so null and the default both clear the row.
    saved = None if gb is None or gb == model.cache_ram_gb else gb
    await store.set_llm_local_cache_ram(ctx, model_id=model_id, gb=saved)
    if before != local_catalog.served_cache_ram_gb(
        model, {} if saved is None else {model_id: saved}
    ):

        async def revert() -> None:
            await store.set_llm_local_cache_ram(ctx, model_id=model_id, gb=stored)

        await _unload_for_pool_resize(
            gateway,
            model,
            revert,
            f"{before:.0f} GB of chat checkpoints",
            because="its memory for chat checkpoints changed — it reloads with the new size",
        )
    return await _snapshot(settings, store, ctx, gateway)


class ImageMinTokensIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # null clears the override (back to the catalog floor); else 1..IMAGE_TOKENS_MAX.
    image_min_tokens: int | None = None


# llama.cpp's own ceiling for this projector family (`set_limit_image_tokens(8, 4096)`), so a
# floor above it could never be honored and would only mislead whoever set it.
IMAGE_TOKENS_MAX = 4096


@router.put("/settings/llm/local-models/{model_id}/image-min-tokens")
async def set_local_image_min_tokens(
    model_id: str,
    body: ImageMinTokensIn,
    principal: PrincipalDep,
    settings: SettingsDep,
    store: SettingsStoreDep,
    gateway: LocalGatewayDep,
) -> LlmSettingsOut:
    """Set (or clear, with null) one model's `--image-min-tokens` floor — how much of an image
    the model actually gets to see.

    This is the knob for small text: a curved bottle label or a receipt comes back garbled at
    a low floor and legible at a high one, and the right value is only findable against real
    photos. 409 when hosting is off, 404 for an unprovisioned id, 422 outside 1..4096 or on a
    model with no projector — a floor on a text-only model would silently do nothing.

    Costs prefill and KV, never weights, so unlike the context window it does not move the
    residency budget. Unloads the model if resident: the floor is a launch flag, so it takes
    effect on the next load."""
    model = _require_provisioned(settings, model_id)
    if not model.supports_vision:
        raise HTTPException(status_code=422, detail=f"{model_id} has no vision projector")
    tokens = body.image_min_tokens
    if tokens is not None and not (1 <= tokens <= IMAGE_TOKENS_MAX):
        raise HTTPException(status_code=422, detail=f"image floor must be 1..{IMAGE_TOKENS_MAX}")
    ctx = ctx_for(principal)
    await store.set_llm_local_image_min_tokens(ctx, model_id=model_id, tokens=tokens)
    await _unload_if_loaded(settings, gateway, model)
    return await _snapshot(settings, store, ctx, gateway)


def _pool_fixed_reason(
    model: local_catalog.LocalModel, pool: slot_roles.KvPool, knob: Literal["window", "slots"]
) -> str:
    """Why a pooled model refuses a window or slot change, in the owner's terms."""
    what = "context window" if knob == "window" else "slot count"
    sizes = ""
    if knob == "window" and pool.cell_choices:
        sizes = (
            " The pool's own size may be set to "
            + " or ".join(f"{c:,}" for c in pool.cell_choices)
            + " tokens."
        )
    if knob == "slots" and pool.slot_choices:
        sizes = " Trial slot counts are set from the debug console."
    return (
        f"{model.label} serves one shared {pool.n_ctx:,}-token memory pool across "
        f"{pool.n_slots} slots shared by every kind of work, so its {what} is fixed. "
        f"Each kind of work has its own limit inside the pool instead.{sizes}"
    )


class ParallelSlotsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # null restores the catalog default; otherwise 1..slots_max(model). On a single-slot model
    # 2 opts into the interactive keep-warm slot. A pooled model accepts only null, its count,
    # or one of its trial counts (`KvPool.slot_choices`).
    slots: int | None = None


# One extra slot is the whole feature: a dedicated interactive slot beside the background one.
# More than two just multiplies KV with no benefit on a single-GPU box, so the API caps it.
PARALLEL_SLOTS_MAX = 2


def slots_max(model: local_catalog.LocalModel) -> int:
    """The largest `-np` the operator may set for `model`.

    PARALLEL_SLOTS_MAX for a standard entry. A pooled model (Flash-Next's role-pinned slots,
    FLASH_NEXT_ENGINE_PLAN §4a) serves exactly its pool's count — the router pins roles by slot
    id, so any other count would send calls to the wrong slot. A model the catalog serves with
    more slots by default is capped at that default: a cap below it would refuse the count it
    already runs at."""
    if model.kv_pool is not None:
        return model.kv_pool.n_slots
    return max(PARALLEL_SLOTS_MAX, model.default_slots)


@router.put("/settings/llm/local-models/{model_id}/parallel-slots")
async def set_local_parallel_slots(
    model_id: str,
    body: ParallelSlotsIn,
    principal: PrincipalDep,
    settings: SettingsDep,
    store: SettingsStoreDep,
    gateway: LocalGatewayDep,
) -> LlmSettingsOut:
    """Set (or clear, with null) one model's llama-server `-np` slot count — on a single-slot
    model the operator's opt-in to a dedicated interactive keep-warm slot, so a primed jerv
    prefix isn't evicted by title/background traffic (docs/runbooks/STRIX_HALO_SETUP.md). 409
    when hosting is off, or for any change on a pooled model (Flash-Next), whose slot count is
    its pool's; 404 for an unprovisioned id; 422 outside 1..slots_max. Each slot carries the full
    window's KV — persists the override (the meter reflects it at once) and unloads the model
    if resident so its next load re-stamps the config with the new `-np`/`-c`."""
    return await set_local_parallel_slots_value(
        model_id, body.slots, settings, store, ctx_for(principal), gateway
    )


async def set_local_parallel_slots_value(
    model_id: str,
    slots: int | None,
    settings: Settings,
    store: SqlSettingsStore,
    ctx: SessionContext,
    gateway: LocalGatewayClient,
) -> LlmSettingsOut:
    """The slot edit itself, shared by the owner screen and the debug console — so the two
    surfaces cannot drift on validation or eviction.

    1 is accepted on every standard model, and stored EXPLICITLY where the catalog default is
    above one slot (the store clears only a count equal to the default). A pooled model takes
    null or its own count (clearing any stale stored count) or one of its trial counts, which
    unloads it so the next load serves that `-np`; a failed unload puts the old count back."""
    model = _require_provisioned(settings, model_id)
    pool = model.kv_pool
    if pool is not None:
        # One of the pool's trial counts (`KvPool.slot_choices`), stored like a pool size; null
        # or the pool's own count clears it, a stale pre-pool count included.
        if slots not in (None, pool.n_slots, *pool.slot_choices):
            raise HTTPException(status_code=409, detail=_pool_fixed_reason(model, pool, "slots"))
        stored = (await store.llm_local_parallel_slots(ctx)).get(model_id)
        before = pool.served_slots(stored)
        saved = slots if slots in pool.slot_choices else None
        await store.set_llm_local_parallel_slots(
            ctx, model_id=model_id, slots=saved, default=model.default_slots
        )
        if before != pool.served_slots(saved):

            async def revert() -> None:
                await store.set_llm_local_parallel_slots(
                    ctx, model_id=model_id, slots=stored, default=model.default_slots
                )

            await _unload_for_pool_resize(gateway, model, revert, f"{before} slots")
        return await _snapshot(settings, store, ctx, gateway)
    high = slots_max(model)
    if slots is not None and not (1 <= slots <= high):
        raise HTTPException(status_code=422, detail=f"slots must be 1..{high}")
    await store.set_llm_local_parallel_slots(
        ctx, model_id=model_id, slots=slots, default=model.default_slots
    )
    await _unload_if_loaded(settings, gateway, model)
    return await _snapshot(settings, store, ctx, gateway)


# The operator may set the floor between 5% and 50% free. Below 5% invites the
# kernel-reclaim hard-freeze the floor exists to prevent (STRIX_HALO_SETUP.md); above 50%
# leaves too little of the box usable to co-reside anything worthwhile. Outside this band the
# knob does more harm than good, so the API refuses it (the store would still sanitize (0,1),
# but the UI never offers out-of-band values and a hand-rolled request shouldn't foot-gun).
FREE_RAM_FRACTION_MIN = 0.05
FREE_RAM_FRACTION_MAX = 0.5


class FreeRamFractionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # null clears the override (revert to the config default); else 0.05..0.5.
    fraction: float | None = None


@router.put("/settings/llm/free-ram-fraction")
async def set_free_ram_fraction(
    body: FreeRamFractionIn,
    principal: PrincipalDep,
    settings: SettingsDep,
    store: SettingsStoreDep,
    gateway: LocalGatewayDep,
) -> LlmSettingsOut:
    """Set (or clear, with null) the residency free-RAM floor — the fraction of RAM the
    evictor keeps free before every local model load. null reverts to the config default;
    else the fraction must be 0.05..0.5 (422 otherwise). Persisted and read live by the
    evictor in both the api and worker processes, so it takes effect on the next model load
    with no restart — no gateway restamp or unload is needed (the floor only sizes evictions,
    not any model's `-c`)."""
    if body.fraction is not None and not (
        FREE_RAM_FRACTION_MIN <= body.fraction <= FREE_RAM_FRACTION_MAX
    ):
        raise HTTPException(
            status_code=422,
            detail=f"fraction must be {FREE_RAM_FRACTION_MIN}..{FREE_RAM_FRACTION_MAX}",
        )
    ctx = ctx_for(principal)
    await store.set_llm_local_free_ram_fraction(ctx, body.fraction)
    return await _snapshot(settings, store, ctx, gateway)


class AutoRestoreIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool


@router.put("/settings/llm/auto-restore")
async def set_auto_restore(
    body: AutoRestoreIn,
    principal: PrincipalDep,
    settings: SettingsDep,
    store: SettingsStoreDep,
    gateway: LocalGatewayDep,
) -> LlmSettingsOut:
    """Turn the end-of-turn restore on or off.

    ON (the default) is the long-standing behavior: when a displacement (an image render, a
    code session, a big one-off) evicts models, the box puts them back once the turn ends, so
    it drifts to a steady state instead of cold-loading on the next turn. OFF stops that, and
    a model comes back only when a turn actually needs it.

    This is a SURPRISE control, not a safety one: every load — restore included — goes through
    the device-memory guard (jbrain.llm.gpu_guard) regardless. What it buys is a box that does
    nothing on its own while the owner is diagnosing it. Read live by the evictor in the api
    process, so it applies to the next turn with no restart."""
    ctx = ctx_for(principal)
    await set_auto_restore_value(store, ctx, enabled=body.enabled)
    return await _snapshot(settings, store, ctx, gateway)


class AvailableIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    available: bool


@router.put("/settings/llm/local-models/{model_id}/available")
async def set_local_available(
    model_id: str,
    body: AvailableIn,
    principal: PrincipalDep,
    settings: SettingsDep,
    store: SettingsStoreDep,
    gateway: LocalGatewayDep,
) -> LlmSettingsOut:
    """Mark a provisioned model available / unavailable to the router — a per-owner runtime
    toggle that keeps the weights (unlike Uninstall). Unavailable models drop out of the
    Available/Resident tabs and can't be staged/loaded; making one unavailable also unloads
    it if resident, to free the memory. The weights stay on disk, so it flips back instantly.
    404 for an unprovisioned id; 409 when hosting is off. No gateway re-stamp — the model
    stays a swap-group member; availability is an app-side roster filter."""
    model = _require_provisioned(settings, model_id)
    ctx = ctx_for(principal)
    unavailable = await store.llm_local_unavailable(ctx)
    if body.available:
        unavailable = [u for u in unavailable if u != model_id]
    elif model_id not in unavailable:
        unavailable.append(model_id)
    await store.set_llm_local_unavailable(ctx, unavailable)
    # Making it unavailable frees its memory now — an unroutable model shouldn't hold RAM.
    if not body.available:
        with contextlib.suppress(LocalGatewayError):
            if model.served_model in await gateway.running():
                with box_events.because("you marked it unavailable"):
                    await gateway.unload(model.served_model)
    return await _snapshot(settings, store, ctx, gateway)


class KeepLoadedIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    keep: bool


@router.put("/settings/llm/local-models/{model_id}/keep-loaded")
async def set_local_keep_loaded(
    model_id: str,
    body: KeepLoadedIn,
    principal: PrincipalDep,
    settings: SettingsDep,
    store: SettingsStoreDep,
    gateway: LocalGatewayDep,
) -> LlmSettingsOut:
    """Pin a model as keep-resident, so the coordinator evicts it LAST.

    The eviction ranking used to be biggest-footprint first, on the reasoning that freeing the
    room costs the fewest unloads. That reasoning threw a 59 GB assistant out of the box to
    seat a 4.3 GB pet model, and no ranking by size could have avoided it: which model matters
    is what the operator uses it FOR. So this is where they say it.

    Loads NOTHING and unloads nothing — a pin is about the ORDER victims are chosen in, not
    about residency now, and a toggle that silently pulled 59 GB of weights off disk would be
    a very expensive surprise. 404 for an unprovisioned id; 409 when hosting is off."""
    _require_provisioned(settings, model_id)
    ctx = ctx_for(principal)
    await store.set_llm_local_keep_loaded(ctx, model_id=model_id, keep=body.keep)
    return await _snapshot(settings, store, ctx, gateway)


@router.post("/settings/llm/local-models/{model_id}/plan-load")
async def plan_load_local_model(
    model_id: str,
    principal: PrincipalDep,
    settings: SettingsDep,
    store: SettingsStoreDep,
    residency: ResidencyDep,
) -> LoadPlanOut:
    """Dry-run: what would loading `model_id` evict right now, and where would the box land?
    No side effects — the settings screen's "stage" preview calls this so the operator sees
    the eviction before committing the load. 404 for an unprovisioned id; 409 when hosting is
    off. `measured` is false when the box can't be read (gateway/meminfo down): the screen
    then just offers the load without an eviction preview."""
    model = _require_provisioned(settings, model_id)
    ctx = ctx_for(principal)
    windows = await store.llm_local_context_windows(ctx)
    plan = await residency.plan_load(model.served_model) if residency is not None else None
    if plan is None:
        return LoadPlanOut(
            model_id=model_id,
            measured=False,
            already_resident=False,
            fits=True,
            over=False,
            over_box=False,
            victims=[],
            resident_gb=0.0,
            projected_gb=0.0,
            ceiling_gb=0.0,
            total_gb=0.0,
        )
    victims: list[EvictionVictimOut] = []
    for served in plan.victims:
        victim = local_catalog.get_by_served(served)
        if victim is None:
            continue  # a served name outside the catalog can't be sized/labelled — skip it
        window = victim.saved_window(windows)
        gb = local_catalog.footprint_gb(victim, window, disk_gb=_disk_gb(settings, victim.id))
        victims.append(EvictionVictimOut(id=victim.id, label=victim.label, gb=round(gb, 1)))
    return LoadPlanOut(
        model_id=model_id,
        measured=True,
        already_resident=plan.already_resident,
        fits=plan.fits,
        over=plan.over,
        over_box=plan.over_box,
        victims=victims,
        resident_gb=round(plan.resident_gb, 1),
        projected_gb=round(plan.projected_gb, 1),
        ceiling_gb=round(plan.ceiling_gb, 1),
        total_gb=round(plan.total_gb, 1),
    )


# Head-room kept free on the weights volume beyond what the queued downloads need: hf stages
# shards under `.cache` before moving them, the kv-prefix store shares the volume, and a volume
# filled to the byte breaks the gateway's config re-stamp along with everything else on it.
INSTALL_DISK_MARGIN_GB = 10.0


def _refuse_short_disk(
    settings: Settings, model: local_catalog.LocalModel, other_queued: Sequence[str]
) -> None:
    """409 when the weights volume cannot hold this download plus every other install still
    queued, with the margin. Refused at QUEUE time, in the PWA, because the alternative is the
    next update's one-shot filling the disk part way through ~90 GB of shards — a failure the
    owner can only see and clean up from a shell they do not have (FLASH_NEXT_ENGINE_PLAN §5).
    Partly-downloaded bytes already on disk count toward the need, so a resumed install is
    not refused for space it already holds."""
    free = local_weights.free_gb(settings.local_models_dir)
    if free is None:
        return

    def _remaining(m: local_catalog.LocalModel) -> float:
        have = local_weights.dir_size_gb(settings.local_models_dir, m.id) or 0.0
        return max(0.0, local_catalog.own_size_gb(m) - have)

    # A `weights_from` entry downloads only its own files, plus its base when the base is
    # neither installed nor queued (the sync installs it alongside).
    wanted = local_catalog.with_bases([model.id, *other_queued])
    pending = [
        m
        for m in local_catalog.selected(wanted)
        if m.id != model.id and m.id not in settings.local_models
    ]
    need = _remaining(model) + sum(_remaining(m) for m in pending) + INSTALL_DISK_MARGIN_GB
    if free < need:
        raise HTTPException(
            status_code=409,
            detail=(
                f"not enough free disk to install {model.id}: it needs ~{_remaining(model):.0f} "
                f"GB more"
                + (
                    f" (plus ~{need - _remaining(model) - INSTALL_DISK_MARGIN_GB:.0f} GB for "
                    "the other pending downloads)"
                    if pending
                    else ""
                )
                + f" and {INSTALL_DISK_MARGIN_GB:.0f} GB of head-room, but only {free:.0f} GB "
                "is free on the models volume. Uninstall a model you no longer use first."
            ),
        )


@router.post("/settings/llm/local-models/{model_id}/install")
async def queue_local_install(
    model_id: str,
    principal: PrincipalDep,
    settings: SettingsDep,
    store: SettingsStoreDep,
    gateway: LocalGatewayDep,
) -> LlmSettingsOut:
    """Queue an un-provisioned catalog model for install — the next update one-shot
    downloads its weights, adds it to LOCAL_MODELS, and restarts the gateway. 409
    when hosting is off or the model is already provisioned; 404 for an unknown id.
    Pure settings write (no download here), so it can't fail on an unreachable
    gateway; the download is followed live via each model's download_gb."""
    return await queue_install_value(model_id, settings, store, ctx_for(principal), gateway)


async def queue_install_value(
    model_id: str,
    settings: Settings,
    store: SqlSettingsStore,
    ctx: SessionContext,
    gateway: LocalGatewayClient,
) -> LlmSettingsOut:
    """The body of `queue_local_install`, shared by the owner screen and the debug console."""
    model = _require_installable(settings, model_id)
    requested = await store.llm_local_provision_requested(ctx)
    _refuse_short_disk(settings, model, [r for r in requested if r != model_id])
    if model_id not in requested:
        requested.append(model_id)
        await store.set_llm_local_provision_requested(ctx, requested)
    # Disjoint-set guard: an id can't be queued for both install and uninstall, or
    # the sync's set algebra is ambiguous. Strip it from the remove queue here, with the base
    # it serves files from, which the sync would keep anyway.
    removing = await store.llm_local_remove_requested(ctx)
    staying = {model_id, model.weights_from}
    if staying & set(removing):
        await store.set_llm_local_remove_requested(ctx, [r for r in removing if r not in staying])
    return await _snapshot(settings, store, ctx, gateway)


@router.delete("/settings/llm/local-models/{model_id}/install")
async def cancel_local_install(
    model_id: str,
    principal: PrincipalDep,
    settings: SettingsDep,
    store: SettingsStoreDep,
    gateway: LocalGatewayDep,
) -> LlmSettingsOut:
    """Remove a model from the install queue. Tolerant of an id no longer in the
    queue (a concurrent update may have just provisioned and cleared it) — returns
    the current snapshot rather than 404 so the drawer always reconciles."""
    return await cancel_install_value(model_id, settings, store, ctx_for(principal), gateway)


async def cancel_install_value(
    model_id: str,
    settings: Settings,
    store: SqlSettingsStore,
    ctx: SessionContext,
    gateway: LocalGatewayClient,
) -> LlmSettingsOut:
    """The body of `cancel_local_install`, shared by the owner screen and the debug console."""
    requested = [r for r in await store.llm_local_provision_requested(ctx) if r != model_id]
    await store.set_llm_local_provision_requested(ctx, requested)
    return await _snapshot(settings, store, ctx, gateway)


@router.post("/settings/llm/local-models/{model_id}/uninstall")
async def queue_local_uninstall(
    model_id: str,
    principal: PrincipalDep,
    settings: SettingsDep,
    store: SettingsStoreDep,
    gateway: LocalGatewayDep,
) -> LlmSettingsOut:
    """Queue a provisioned catalog model for uninstall — the next update one-shot
    drops it from LOCAL_MODELS (so it stops being served/enabled) and, behind hard
    guards, prunes its weights. 409 when hosting is off or the model isn't
    provisioned; 404 for an unknown id. Pure settings write (no disk/gateway action
    here), so it can't fail on an unreachable gateway; the removal lands on update."""
    return await queue_uninstall_value(model_id, settings, store, ctx_for(principal), gateway)


async def queue_uninstall_value(
    model_id: str,
    settings: Settings,
    store: SqlSettingsStore,
    ctx: SessionContext,
    gateway: LocalGatewayClient,
) -> LlmSettingsOut:
    """The body of `queue_local_uninstall`, shared by the owner screen and the debug console."""
    model = _require_uninstallable(settings, model_id)
    removing = await store.llm_local_remove_requested(ctx)
    # The sync keeps a base while an entry that serves its files stays (`with_bases`), so an
    # uninstall here would be accepted and then silently undone. Refuse it up front instead,
    # unless the dependent is itself queued for removal.
    requested = await store.llm_local_provision_requested(ctx)
    users = [
        m.id
        for m in local_catalog.CATALOG
        if m.weights_from == model_id
        and (m.id in settings.local_models or m.id in requested)
        and m.id not in removing
    ]
    if users:
        raise HTTPException(
            status_code=409,
            detail=f"{', '.join(users)} serves files from {model_id}; uninstall it first",
        )
    queued = [model_id, *_freed_hidden_base(settings, model, requested, removing)]
    if any(q not in removing for q in queued):
        removing.extend(q for q in queued if q not in removing)
        await store.set_llm_local_remove_requested(ctx, removing)
    # Disjoint-set guard: an id can't be queued for both install and uninstall, or
    # the sync's set algebra is ambiguous. Strip it from the install queue here.
    if any(q in requested for q in queued):
        await store.set_llm_local_provision_requested(
            ctx, [r for r in requested if r not in queued]
        )
    return await _snapshot(settings, store, ctx, gateway)


def _freed_hidden_base(
    settings: Settings,
    model: local_catalog.LocalModel,
    requested: Sequence[str],
    removing: Sequence[str],
) -> list[str]:
    """`model`'s weights base when the owner never sees it (`local_catalog.listed`) and no other
    entry that stays reads it — removed with `model`, since the list offers no way to remove it
    on its own and its weights would otherwise stay on the box for good."""
    base = local_catalog.get(model.weights_from) if model.weights_from else None
    if base is None or local_catalog.listed(base):
        return []
    if base.id not in settings.local_models and _disk_gb(settings, base.id) is None:
        return []
    still_read = any(
        m.weights_from == base.id
        and m.id != model.id
        and (m.id in settings.local_models or m.id in requested)
        and m.id not in removing
        for m in local_catalog.CATALOG
    )
    return [] if still_read else [base.id]


@router.delete("/settings/llm/local-models/{model_id}/uninstall")
async def cancel_local_uninstall(
    model_id: str,
    principal: PrincipalDep,
    settings: SettingsDep,
    store: SettingsStoreDep,
    gateway: LocalGatewayDep,
) -> LlmSettingsOut:
    """Remove a model from the uninstall queue. Tolerant of an id no longer in the
    queue (a concurrent update may have just removed and cleared it) — returns the
    current snapshot rather than 404 so the drawer always reconciles."""
    return await cancel_uninstall_value(model_id, settings, store, ctx_for(principal), gateway)


async def cancel_uninstall_value(
    model_id: str,
    settings: Settings,
    store: SqlSettingsStore,
    ctx: SessionContext,
    gateway: LocalGatewayClient,
) -> LlmSettingsOut:
    """The body of `cancel_local_uninstall`, shared by the owner screen and the debug console."""
    # A model that stays keeps the base it serves files from, so that base's queued removal
    # goes too rather than being silently undone by the sync.
    model = local_catalog.get(model_id)
    staying = {model_id, model.weights_from if model else ""}
    removing = [r for r in await store.llm_local_remove_requested(ctx) if r not in staying]
    await store.set_llm_local_remove_requested(ctx, removing)
    return await _snapshot(settings, store, ctx, gateway)


async def snapshot(
    settings: Settings,
    store: SqlSettingsStore,
    ctx: SessionContext,
    gateway: LocalGatewayClient,
) -> LlmSettingsOut:
    """The full LLM-settings snapshot under `ctx`. Public entry shared by the
    owner settings screen and the owner debug console (api/debug.py)."""
    return await _snapshot(settings, store, ctx, gateway)


async def apply_overrides(
    body: LlmSettingsPut,
    settings: Settings,
    store: SqlSettingsStore,
    ctx: SessionContext,
    gateway: LocalGatewayClient,
) -> LlmSettingsOut:
    """Validate and persist per-task routing overrides, then return the snapshot.
    Shared by the owner PUT and the debug console so both enforce the same rules
    (known task, known provider, vision-capable for vision tasks)."""
    for task in body.tasks:
        if task not in TASK_DEFAULTS:
            raise HTTPException(status_code=422, detail=f"unknown task: {task}")
        # The auto-title tasks are hidden from the picker and follow the chat model (the
        # router ignores their own overrides); reject a direct write so a pin can't be
        # created that the router would only ignore anyway.
        if task in _HIDDEN_TASKS:
            raise HTTPException(
                status_code=422, detail=f"task is not independently routable: {task}"
            )
    overrides = await store.llm_task_overrides(ctx)
    choices = {
        c.id: c for c in provider_choices(settings, await store.llm_local_engine_effective(ctx))
    }
    for task, choice in body.tasks.items():
        picked = choices.get(choice.provider)
        # Unknown id, or a local model offered only when local hosting is enabled.
        if picked is None:
            raise HTTPException(status_code=422, detail=f"unknown provider: {choice.provider}")
        # A vision task must draw a vision-capable provider — the UI filters this,
        # but enforce it server-side so a direct PUT can't send images to a
        # text-only local model (the stored override outranks the prompt tier).
        if is_vision_task(task) and not picked.supports_vision:
            raise HTTPException(
                status_code=422,
                detail=f"{choice.provider} cannot serve vision task {task}",
            )
        entry: dict[str, str] = {"spec": picked.spec}
        # reasoning_effort is meaningful only for a reasoning-capable model (a local
        # gpt-oss/GLM/Qwen); drop it otherwise so the stored shape stays clean
        # and the router never misapplies it to a model with no thinking channel.
        if picked.supports_reasoning:
            entry["reasoning_effort"] = choice.reasoning_effort or REASONING_DEFAULT
        overrides[task] = entry
    await store.upsert(ctx, LLM_TASK_OVERRIDES_KEY, overrides)
    return await _snapshot(settings, store, ctx, gateway)


class EngineEffortsPut(BaseModel):
    """A batch of per-engine level changes, applied together. A level sets the row; null clears
    it (the task falls back to its tier, the tier to today's effort). Keys absent are left."""

    model_config = ConfigDict(extra="forbid")

    tiers: dict[str, str | None] = {}
    tasks: dict[str, str | None] = {}


class EngineEffortIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    effort: str


def validate_engine_efforts(
    engine: str, body: EngineEffortsPut
) -> dict[engine_effort.RowKey, str | None]:
    """The rows `body` would write on `engine`, or a 422 for the first bad entry: an engine
    without levels, an unknown tier or task (or the hidden title task, which follows the chat
    model), or a level the engine's model does not honor. Writes nothing."""
    if engine not in engines.SELECTABLE:
        raise HTTPException(status_code=422, detail=f"unknown or retired engine: {engine}")
    target = cast(engines.Engine, engine)
    levels = engine_effort.levels_for(target)
    if not levels:
        raise HTTPException(
            status_code=422,
            detail=f"the {engines.LABEL[target]} engine has no per-engine reasoning levels",
        )
    changes: dict[engine_effort.RowKey, str | None] = {}
    for scope, entries in (("tier", body.tiers), ("task", body.tasks)):
        for key, level in entries.items():
            if scope == "tier" and key not in EFFORT_TIERS:
                raise HTTPException(status_code=422, detail=f"unknown tier: {key}")
            if (
                scope == "task"
                and key not in CODE_TASKS
                and (key not in TASK_DEFAULTS or key in _EFFORT_HIDDEN_TASKS)
            ):
                raise HTTPException(status_code=422, detail=f"unknown task: {key}")
            if level is not None and level not in levels:
                raise HTTPException(
                    status_code=422,
                    detail=f"{engines.LABEL[target]} takes {', '.join(levels)}; not {level!r}",
                )
            changes[(target, scope, key)] = level
    return changes


async def apply_engine_efforts(
    engine: str,
    body: EngineEffortsPut,
    settings: Settings,
    store: SqlSettingsStore,
    ctx: SessionContext,
    gateway: LocalGatewayClient,
) -> LlmSettingsOut:
    """Validate every change, then write them in one transaction and return the snapshot.
    Shared by the owner routes and the debug console; a 422 writes nothing."""
    changes = validate_engine_efforts(engine, body)
    if changes:
        await store.set_llm_engine_efforts(ctx, changes)
    return await _snapshot(settings, store, ctx, gateway)


class EngineReplayIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    on: bool


def validate_engine_replay(engine: str) -> engines.Engine:
    """`engine`, or a 422 for one the reasoning card does not show (unknown, or no sole model
    that reasons). Writes nothing."""
    if engine not in engines.SELECTABLE:
        raise HTTPException(status_code=422, detail=f"unknown or retired engine: {engine}")
    target = cast(engines.Engine, engine)
    if not engine_effort.levels_for(target):
        raise HTTPException(
            status_code=422,
            detail=f"the {engines.LABEL[target]} engine has no reasoning settings",
        )
    return target


async def apply_engine_replay(
    engine: str,
    body: EngineReplayIn,
    settings: Settings,
    store: SqlSettingsStore,
    ctx: SessionContext,
    gateway: LocalGatewayClient,
) -> LlmSettingsOut:
    """Turn the replay of earlier thinking on or off for `engine` and return the snapshot.
    Shared by the owner route and the debug console; a 422 writes nothing."""
    target = validate_engine_replay(engine)
    await store.set_llm_engine_replay(ctx, target, body.on)
    return await _snapshot(settings, store, ctx, gateway)


def _one_engine_effort(scope: str, key: str, level: str | None) -> EngineEffortsPut:
    if scope == "tier":
        return EngineEffortsPut(tiers={key: level})
    if scope == "task":
        return EngineEffortsPut(tasks={key: level})
    raise HTTPException(status_code=422, detail=f"unknown scope: {scope} (task or tier)")


async def _refuse_off_engine(
    store: SqlSettingsStore | None,
    model: local_catalog.LocalModel,
    ctx: SessionContext | None,
) -> None:
    """409 with the snapshot's own `blocked_reason` sentence when `model` belongs to the engine
    that is not serving — checked before admission, because the PWA showed a bare 409 when
    Flash-Next's Load was pressed while Standard served."""
    if store is None:
        return
    # Under the caller's own (owner) context; the system context only for a caller that has
    # none (a CLI), which still reads as the owner's box.
    active = await store.llm_local_engine_effective(ctx or queue.SYSTEM_CTX)
    blocked = local_catalog.load_blocked_reason(model, active)
    if blocked is not None:
        raise HTTPException(status_code=409, detail=blocked)


async def _admit_or_409(residency: ResidencyCoordinator | None, served_model: str) -> None:
    """Evict-to-fit before a deliberate operator warm — load or prime — or refuse with a 409.

    `free_room`, not `ensure_room`, for BOTH. An operator load is plainly a steady-state
    change: they asked for this model, so the victim stays gone until they say otherwise
    (else the next turn's restore would fight the operator).

    A prime is the measurement instrument for prefill experiments, so `ensure_room` looks
    right — record the victim, put it back afterwards. It is not, because on this path there
    is no afterwards: `schedule_restore` fires only from a finished agent turn
    (`api/agent.py`) and from code-mode power-off (`api/jcode.py`), and the debug console is
    neither. `ensure_room` here would record a displacement nothing ever drains, so victims
    would accumulate across an experiment and then reload EN MASSE during whatever unrelated
    chat turn happened next — plausibly evicting the model the owner had just primed, which
    corrupts the measurement they ran the instrument for. A prime therefore evicts like a
    load, and DEBUG_ACCESS.md says to reload afterwards.

    Note what this does NOT protect against: if the victim is the primary local chat model and
    auto-restore is on, `WarmKeeper` reloads it on its own 60 s tick — independently of
    `_displaced`, because it is priming, not restoring — and that reload can evict the model
    just primed. Nothing here can prevent it; the runbook tells the operator to check the
    toggle before an experiment.

    A model that cannot fit even after evicting everything is refused and nothing is
    evicted.

    A `None` coordinator (local hosting off, or a test that wires none) admits — there is no
    budget to hold. That is the one permissive branch left, and it is explicit."""
    if residency is None:
        return
    try:
        await residency.free_room(served_model)
    except ResidencyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


async def _warm_identity(
    served_model: str,
    *,
    settings_store: SqlSettingsStore | None,
    kv_prefix: "KvPrefixStore | None",
    registry: ToolRegistry | None,
) -> tuple[
    str | None,
    "Callable[[], Awaitable[object]] | None",
    "Callable[[int], Awaitable[object]] | None",
]:
    """(warm_reasoning_effort, before_warm, after_warm) for a gateway load's warm-up.

    The effort is part of the RENDERED prompt (the template writes it into the leading
    tokens), so the warm must carry exactly what a routed agent.turn would — else it primes
    a prefix no turn ever sends, at full prefill cost (observed live 2026-08-23). The
    before_warm hook restores the saved KV slot ahead of the warm, turning that prefill
    into a cache hit; on a single-slot server the order is what stops the warm from
    clobbering the restored cache. The after_warm hook saves the just-warmed slot to disk
    — the load-time twin of the keeper's save-after-prime, and the only save moment a
    NON-agent model (e.g. a picker-loaded qwen, whose ~170 s warm this repays exactly
    once per fingerprint) ever gets; when the file already exists it is an LRU touch, not
    a rewrite. All hooks are best-effort and None-tolerant."""
    stored: str | None = None
    engine_level: str | None = None
    if settings_store is not None:
        with contextlib.suppress(Exception):
            entry = (await settings_store.llm_task_overrides(queue.SYSTEM_CTX)).get(
                kv_prefix_mod.AGENT_TURN_TASK
            ) or {}
            stored = entry.get("reasoning_effort")
        # The level a routed turn would carry on this model's engine, so a Flash-Next warm
        # renders the same leading tokens as the turn it warms for.
        engine = local_catalog.engine_of(served_model)
        if engine != engines.STANDARD:
            with contextlib.suppress(Exception):
                efforts = await settings_store.llm_engine_efforts(queue.SYSTEM_CTX)
                engine_level, _scope = efforts.resolve(
                    engine,
                    kv_prefix_mod.AGENT_TURN_TASK,
                    task_tier(kv_prefix_mod.AGENT_TURN_TASK),
                )
    effort = llm_router.warm_reasoning_effort(
        kv_prefix_mod.AGENT_TURN_TASK, served_model, stored, engine_level
    )
    before_warm: Callable[[], Awaitable[object]] | None = None
    after_warm: Callable[[int], Awaitable[object]] | None = None
    if kv_prefix is not None and registry is not None:
        store = kv_prefix
        reg = registry

        async def _restore() -> object:
            p_system, p_tools, _hidden = await jerv_prime_inputs(reg, served_model)
            return await store.restore_if_lost(
                served_model, p_system, p_tools, reasoning_effort=effort
            )

        async def _save(prompt_tokens: int) -> object:
            p_system, p_tools, _hidden = await jerv_prime_inputs(reg, served_model)
            return await store.save_after_prime(
                served_model, p_system, p_tools, prompt_tokens, reasoning_effort=effort
            )

        before_warm = _restore
        after_warm = _save
    return effort, before_warm, after_warm


async def gateway_load(
    model_id: str,
    settings: Settings,
    gateway: LocalGatewayClient,
    *,
    residency: ResidencyCoordinator | None,
    registry: ToolRegistry | None = None,
    settings_store: SqlSettingsStore | None = None,
    kv_prefix: "KvPrefixStore | None" = None,
    ctx: SessionContext | None = None,
) -> LoadedModelsOut:
    """Warm one provisioned model into the gateway. Shared by the owner screen and
    the debug console. 404/409 for unprovisioned/off; 502 if the gateway rejects.

    `residency` is a REQUIRED keyword, and the admission happens here rather than in the
    route. It used to live in the owner route only, so the debug console's load reached
    `gateway.load` with nothing having evicted to fit — one of exactly two naked loads on
    this box, and both were on the debug console, the surface the owner reaches when the
    box is already in trouble. Required-and-explicit means a new route cannot quietly
    become a third.

    The warm-up primes the interactive chat persona (jerv) — its system prompt AND its
    tool schemas — into the gateway KV cache so the operator's first conversation turn
    reuses that prefix instead of paying the cold persona+tools prefill (the 60-90s
    first-response latency owners hit right after Load,
    docs/reference/PROMPT_CACHE.md). The tools MUST be primed too: under the
    gateway's `--jinja` the template renders them into the prompt's leading tokens, so a
    persona-only warm diverges from a real (tool-carrying) turn before the reusable prefix
    ends and the reuse misses. `registry` supplies those schemas (via `jerv_prime_spec`);
    without it — a build with no agent wired — the warm falls back to persona-only."""
    model = _require_provisioned(settings, model_id)
    await _refuse_off_engine(settings_store, model, ctx)
    await _admit_or_409(residency, model.served_model)
    warm_system: str | None = AGENTS["jerv"].prompt
    warm_tools: list[dict[str, object]] | None = None
    if registry is not None:
        # Pass the model being loaded so the model-gated canvas pair is resolved exactly
        # here — a prefix primed with a different tool block than the turn will send is
        # worse than no prime, since the reuse misses from the tools block onward.
        warm_system, warm_tools = await jerv_prime_spec(registry, model.served_model)
    effort, before_warm, after_warm = await _warm_identity(
        model.served_model,
        settings_store=settings_store,
        kv_prefix=kv_prefix,
        registry=registry,
    )
    try:
        with box_events.because("you loaded it"):
            await gateway.load(
                model.served_model,
                warm_system=warm_system,
                warm_tools=warm_tools,
                warm_reasoning_effort=effort,
                before_warm=before_warm,
                after_warm=after_warm,
            )
    except gpu_guard.GpuBudgetError as exc:
        # 409, not an uncaught 500. A device refusal is the same class of answer as the
        # residency refusal above — "it does not fit, and nothing was evicted" — and this
        # route's own docstring promises 409 for it. It reached the owner as a bare 500.
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except LocalGatewayError as exc:
        raise HTTPException(status_code=502, detail=f"gateway load failed: {exc}") from exc
    return LoadedModelsOut(loaded=sorted(await _loaded_ids(settings, gateway)), reachable=True)


async def gateway_unload(
    model_id: str, settings: Settings, gateway: LocalGatewayClient
) -> LoadedModelsOut:
    """Evict one provisioned model from the gateway. Shared by the owner screen and
    the debug console. 404/409 for unprovisioned/off; 502 if the gateway rejects."""
    model = _require_provisioned(settings, model_id)
    try:
        with box_events.because("you unloaded it"):
            await gateway.unload(model.served_model)
    except LocalGatewayError as exc:
        raise HTTPException(status_code=502, detail=f"gateway unload failed: {exc}") from exc
    return LoadedModelsOut(loaded=sorted(await _loaded_ids(settings, gateway)), reachable=True)


def _validate_extra_args(
    args: list[str], model: local_catalog.LocalModel | None = None
) -> list[str]:
    """Reject anything not on EXTRA_ARG_FLAGS (`jbrain.llm.launch_flags.validate`, which the
    config renderer also re-applies to what is stored). 422 rather than a silent drop — a
    caller that thinks it set a flag and did not would misread every measurement that
    follows."""
    gufo = model is not None and model.engine == engines.GUFO
    try:
        cleaned = launch_flags.validate(args, gufo=gufo)
    except launch_flags.LaunchFlagError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    _refuse_unbudgeted_vision(cleaned, model)
    return cleaned


def _refuse_unbudgeted_vision(args: list[str], model: local_catalog.LocalModel | None) -> None:
    """Refuse `-fa 0` on a model carrying a vision projector.

    `-fa` is on the allowlist for the "is it the GPU?" bisect, and on a TEXT-ONLY model turning
    it off is exactly the cheap experiment it looks like. On a vision model it is not: it swaps
    the CLIP attention workspace from the linear branch the residency budget assumes to the
    quadratic one, ~0.47 GiB to ~16 GiB, unbudgeted and unguarded (the load already passed; the
    balloon arrives on the first full-resolution image).

    Refused rather than budgeted because the honest alternative — threading the served `-fa`
    into `footprint_gb` and `load_footprint_gb` — is a real change to the memory model, and
    shipping the flag before that lands would put a host hang one API call away."""
    if model is None or not model.mmproj_include:
        return
    for i, token in enumerate(args):
        if token == "-fa" and i + 1 < len(args) and args[i + 1].lower() in _FLASH_ATTENTION_OFF:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"-fa {args[i + 1]!r} is refused on {model.id}: it carries a vision "
                    "projector, and disabling flash attention swaps the CLIP workspace to the "
                    "quadratic branch (~0.47 GB -> ~16 GB) that the residency budget does not "
                    "model. Use it on a text-only model, or budget it first."
                ),
            )


async def set_local_extra_args(
    model_id: str,
    args: list[str],
    settings: Settings,
    store: SqlSettingsStore,
    ctx: SessionContext,
    gateway: LocalGatewayClient,
) -> LlmSettingsOut:
    """Set (or clear, with an empty list) one model's extra llama-server flags, re-stamp the
    gateway config, and unload the model so its next request relaunches with them.

    Same shape as the context-window and slot setters — persist, regenerate, evict — because a
    running llama-server cannot change its launch flags any more than it can resize its KV."""
    model = _require_provisioned(settings, model_id)
    validated = _validate_extra_args(args, model)
    await store.set_llm_local_extra_args(ctx, model_id=model_id, args=validated)
    await _unload_if_loaded(settings, gateway, model)
    return await _snapshot(settings, store, ctx, gateway)


async def gateway_props(
    model_id: str,
    settings: Settings,
    gateway: LocalGatewayClient,
    windows: Mapping[str, int] | None = None,
) -> dict[str, object]:
    """llama-server's `/props` for one model — build identity, real `n_ctx`, slot count.

    On a pooled model llama-server's `n_ctx` is the most ONE slot may grow to, not the pool,
    so the pool and its role caps ride along as `kv_pool` for whoever reads the number — at
    the saved pool size when `windows` (the per-model overrides) is given."""
    model = _require_provisioned(settings, model_id)
    try:
        props = await gateway.props(model.served_model)
    except LocalGatewayError as exc:
        raise HTTPException(status_code=502, detail=f"gateway props failed: {exc}") from exc
    pool = _kv_pool_out(local_catalog.effective_pool(model, windows))
    return props if pool is None else {**props, "kv_pool": pool.model_dump()}


async def gateway_slots(
    model_id: str, settings: Settings, gateway: LocalGatewayClient
) -> dict[str, object]:
    """llama-server's `/slots` for one model — the only reliable answer to "is speculation
    actually drafting?", since `/props`'s `speculative.types` reads "none" on every build."""
    model = _require_provisioned(settings, model_id)
    try:
        return {"slots": await gateway.slots(model.served_model)}
    except LocalGatewayError as exc:
        raise HTTPException(status_code=502, detail=f"gateway slots failed: {exc}") from exc


async def gateway_metrics(
    model_id: str, settings: Settings, gateway: LocalGatewayClient
) -> dict[str, object]:
    """llama-server's Prometheus `/metrics` for one model, plus the speculative counters
    pulled out of it.

    `spec` is the point: drafted vs accepted tokens, and the derived accept rate. That is the
    measure of whether MTP is earning its keep and whether `--spec-draft-n-max` sits at the
    right depth — which until now could only be inferred from wall-clock timings. `raw` is
    kept so a counter this parser doesn't know about is still reachable."""
    model = _require_provisioned(settings, model_id)
    try:
        text = await gateway.metrics(model.served_model)
    except LocalGatewayError as exc:
        raise HTTPException(status_code=502, detail=f"gateway metrics failed: {exc}") from exc
    return {"spec": parse_spec_counters(text), "raw": text}


async def set_auto_restore_value(
    store: SqlSettingsStore, ctx: SessionContext, *, enabled: bool
) -> dict[str, object]:
    """Set the end-of-turn restore toggle. The owner route's body, callable from the debug
    surface too — one implementation, so the two cannot drift.

    Read live by the evictor in the api process, so it applies to the next turn with no
    restart."""
    await store.set_llm_local_auto_restore(ctx, enabled)
    return {"auto_restore": enabled, "applies": "on the next turn"}


async def kv_prefix_state(
    settings: Settings,
    gateway: LocalGatewayClient,
    *,
    kv_prefix: "KvPrefixStore | None",
    registry: ToolRegistry | None = None,
    settings_store: SqlSettingsStore | None = None,
) -> dict[str, object]:
    """The whole prompt-cache state, for the owner debug console — the answer to "is the KV
    cache actually working?", which no surface on this box could previously give.

    Three things it reports that nothing else does. The COUNTERS separate a healthy quiet
    store from one that has not worked since boot: both emit no rows anywhere else, because
    only the two success paths ever wrote a box event. The per-model STATE resolves the
    fingerprint a turn would look for against the file actually on disk, so an identity drift
    (a tool-set flap, an effort change, a reinstalled model renumbering `--port`) reads as
    `cold_no_file` with the drifted component named rather than as an unexplained slow turn.
    And `reuse` carries llama-server's own cumulative prompt-cache counters, which are the
    authoritative signal — the per-slot `n_prompt_tokens_cache` in `/slots` is zeroed on
    release and reads 0 whether reuse was total or nonexistent.

    Every probe is best-effort: a model that will not answer reports its error and the rest of
    the read still lands. Nothing here loads, evicts or mutates anything."""
    if kv_prefix is None:
        raise HTTPException(status_code=409, detail="the prompt-cache store is not wired")
    probes: list[tuple[str, str, Sequence[LlmTool], str | None]] = []
    efforts: dict[str, str | None] = {}
    if registry is not None:
        for model_id in sorted(settings.local_models):
            model = local_catalog.get(model_id)
            if model is None:
                continue
            served = model.served_model
            # The identity is resolved through the SAME helper the keeper's and the load's
            # saves use, so this read cannot disagree with them about which file a turn
            # would want — two implementations of one identity is the bug class this
            # instrument exists to catch, and it must not introduce a third.
            effort, _before, _after = await _warm_identity(
                served,
                settings_store=settings_store,
                kv_prefix=kv_prefix,
                registry=registry,
            )
            efforts[served] = effort
            with contextlib.suppress(Exception):
                p_system, p_tools, _hidden = await jerv_prime_inputs(registry, served)
                probes.append((served, p_system, p_tools, effort))
    state = await kv_prefix.snapshot(probes)
    # llama-server's own reuse counters, per resident model. Cumulative since the server
    # started: a rate near 0 on a box that has been answering turns means the prefix is not
    # being reused at all, whatever this store reports about its files.
    reuse: dict[str, object] = {}
    for served in sorted({p[0] for p in probes}):
        try:
            text = await gateway.metrics(served)
        except Exception as exc:  # noqa: BLE001 — one unreadable model must not fail the read
            reuse[served] = {"error": str(exc)}
            continue
        counters = parse_spec_counters(text)
        reuse[served] = {
            k: counters[k]
            for k in ("prompt_tokens_cached_total", "prompt_tokens_total", "cache_hit_rate")
            if k in counters
        }
    state["reuse"] = reuse
    state["resolved_effort"] = efforts
    return state


async def kv_prefix_clear(
    settings: Settings,
    *,
    kv_prefix: "KvPrefixStore | None",
    model_id: str | None = None,
) -> dict[str, object]:
    """Delete the prompt cache's files — all of them, or one model's.

    The no-terminal twin of `rm -rf .kvslots` (CLAUDE.md #10), and it exists for exactly the
    reason `drop-page-cache` does: reclaiming this space was host shell, which the owner
    running this box remotely does not have. Measured on the box at 94% of the budget with no
    way to act on it.

    Safe at any time. A deleted file costs at most one re-prefill — the behavior without this
    store at all — and the next prime writes it back. It never touches a resident slot, so a
    conversation in flight keeps its KV."""
    if kv_prefix is None:
        raise HTTPException(status_code=409, detail="the prompt-cache store is not wired")
    served: str | None = None
    if model_id is not None:
        served = _require_provisioned(settings, model_id).served_model
    return await kv_prefix.clear(served)


async def set_kv_prefix_budget(
    store: SqlSettingsStore,
    ctx: SessionContext,
    *,
    gb: int,
    kv_prefix: "KvPrefixStore | None" = None,
) -> dict[str, object]:
    """Set the prompt cache's disk allowance, in GiB — stored, and applied to the live store
    when one is wired (the next save prunes to it). Bounded here rather than in the store
    because this number bounds a delete loop: the floor is one file's worth (a ~1.1 GB slot
    file plus its sidecar), below which the store would evict everything it just saved."""
    if not LLM_KV_PREFIX_BUDGET_GB_MIN <= gb <= LLM_KV_PREFIX_BUDGET_GB_MAX:
        raise HTTPException(
            status_code=422,
            detail=f"budget must be {LLM_KV_PREFIX_BUDGET_GB_MIN}..{LLM_KV_PREFIX_BUDGET_GB_MAX}"
            " GiB",
        )
    await store.set_llm_kv_prefix_budget_gb(ctx, gb)
    if kv_prefix is None:
        return {"budget_gb": gb, "applies": "on the next api restart"}
    kv_prefix.configure(max_store_bytes=gb * 1024**3)
    return {"budget_gb": gb, "applies": "now (the next save prunes to it)"}


async def set_kv_conversation_cache(
    store: SqlSettingsStore,
    ctx: SessionContext,
    *,
    enabled: bool,
    kv_prefix: "KvPrefixStore | None" = None,
) -> dict[str, object]:
    """Turn conversation files on or off (FLASH_NEXT_ENGINE_PLAN F4c) — stored and applied
    live. Off stops new saves and restores and deletes every conversation file."""
    await store.set_llm_kv_conversation_cache(ctx, enabled)
    removed = 0
    if kv_prefix is not None:
        kv_prefix.configure(conversations=enabled)
        if not enabled:
            removed = await kv_prefix.clear_conversations()
    return {
        "conversation_cache": enabled,
        "files_removed": removed,
        "applies": "now" if kv_prefix else "on restart",
    }


async def set_slot_idle_timeout(
    store: SqlSettingsStore,
    ctx: SessionContext,
    *,
    minutes: int,
    kv_prefix: "KvPrefixStore | None" = None,
) -> dict[str, object]:
    """Set the pooled engine's conversation-slot idle timeout (WARM_SLOT_POOL_PLAN §2), in
    minutes — stored, and applied to the live store when one is wired (its keeper's next
    settled tick frees what is past it)."""
    if not LLM_SLOT_IDLE_TIMEOUT_MIN_MIN <= minutes <= LLM_SLOT_IDLE_TIMEOUT_MIN_MAX:
        raise HTTPException(
            status_code=422,
            detail=f"timeout must be {LLM_SLOT_IDLE_TIMEOUT_MIN_MIN}.."
            f"{LLM_SLOT_IDLE_TIMEOUT_MIN_MAX} minutes",
        )
    await store.set_llm_slot_idle_timeout_min(ctx, minutes)
    if kv_prefix is None:
        return {"idle_timeout_min": minutes, "applies": "on the next api restart"}
    kv_prefix.configure(idle_timeout_s=minutes * 60.0)
    return {"idle_timeout_min": minutes, "applies": "now (the keeper's next tick)"}


async def gateway_prime(
    model_id: str,
    settings: Settings,
    gateway: LocalGatewayClient,
    *,
    residency: ResidencyCoordinator | None,
    registry: ToolRegistry | None = None,
    settings_store: SqlSettingsStore | None = None,
    kv_prefix: "KvPrefixStore | None" = None,
    ctx: SessionContext | None = None,
) -> dict[str, object]:
    """Prime one model with the real jerv prefix and TIME it — the measurement instrument for
    prefill experiments. `elapsed_ms` is the number that matters: a cold prefill and a
    post-restore prefill differ by ~50x, which is the only reliable way to tell whether a KV
    restore actually took effect (a restore returns 200 either way).

    Admits through `residency` first, for the same reason `gateway_load` does: this reached
    `gateway.load` with no eviction at all, and it is reachable only from the debug console."""
    model = _require_provisioned(settings, model_id)
    await _refuse_off_engine(settings_store, model, ctx)
    await _admit_or_409(residency, model.served_model)
    warm_system: str | None = AGENTS["jerv"].prompt
    warm_tools: list[dict[str, object]] | None = None
    if registry is not None:
        warm_system, warm_tools = await jerv_prime_spec(registry, model.served_model)
    effort, before_warm, after_warm = await _warm_identity(
        model.served_model,
        settings_store=settings_store,
        kv_prefix=kv_prefix,
        registry=registry,
    )
    # Whether the model is ALREADY resident decides what the baseline means, and it has to be
    # asked before the load, which is the thing that changes it.
    try:
        resident = model.served_model in await gateway.running()
    except Exception:  # noqa: BLE001 — an unknown residency just costs the reuse line
        resident = True
    before = await _reuse_counters(gateway, model.served_model, resident=resident)
    started = time.monotonic()
    try:
        await gateway.load(
            model.served_model,
            warm_system=warm_system,
            warm_tools=warm_tools,
            warm_reasoning_effort=effort,
            before_warm=before_warm,
            after_warm=after_warm,
        )
    except gpu_guard.GpuBudgetError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except LocalGatewayError as exc:
        raise HTTPException(status_code=502, detail=f"gateway prime failed: {exc}") from exc
    elapsed_ms = round((time.monotonic() - started) * 1000)
    out: dict[str, object] = {
        "model": model.served_model,
        "elapsed_ms": elapsed_ms,
        "tool_count": len(warm_tools or []),
        "system_chars": len(warm_system or ""),
    }
    # The reuse DELTA across this one prime. `elapsed_ms` alone only implies a cache hit (a
    # restore returns 200 either way, and a fast prime could just be a short prefix); these
    # two counters say it outright — `cached` is prompt tokens llama-server did not have to
    # process. A prime whose `reuse_rate` is ~1.0 proves the restore took effect end to end,
    # which is the one claim this whole mechanism rests on and could not previously make.
    after = await _reuse_counters(gateway, model.served_model)
    if before is not None and after is not None:
        cached = round(after[0] - before[0])
        processed = round(after[1] - before[1])
        out["reuse"] = {
            "cached_tokens": cached,
            "processed_tokens": processed,
            "reuse_rate": (
                round(cached / (cached + processed), 4) if (cached + processed) > 0 else None
            ),
        }
    return out


async def _reuse_counters(
    gateway: LocalGatewayClient, served_model: str, *, resident: bool = True
) -> tuple[float, float] | None:
    """(prompt tokens served from cache, prompt tokens processed) since the server started,
    or None when they cannot be read. Cumulative by nature — only a delta across a known
    request means anything, which is why both callers bracket one.

    `resident=False` returns a ZERO baseline rather than None. llama-swap starts a fresh
    llama-server per load, so a model that is not resident has no counters to read AND no
    history to subtract — its next reading IS the delta. Without this the cold-load prime
    could never report reuse, which is the one case the measurement exists for: whether the
    DISK restore spared the prefill. (Reading `/metrics` on a non-resident model is refused
    outright, by design — reaching it would load the model outside the residency budget.)"""
    if not resident:
        return (0.0, 0.0)
    try:
        counters = parse_spec_counters(await gateway.metrics(served_model))
    except Exception:  # noqa: BLE001 — a measurement must never fail the thing it measures
        return None
    cached = counters.get("prompt_tokens_cached_total")
    processed = counters.get("prompt_tokens_total")
    if cached is None or processed is None:
        return None
    return (cached, processed)


@router.put("/settings/llm")
async def update_llm_settings(
    body: LlmSettingsPut,
    principal: PrincipalDep,
    settings: SettingsDep,
    store: SettingsStoreDep,
    gateway: LocalGatewayDep,
) -> LlmSettingsOut:
    return await apply_overrides(body, settings, store, ctx_for(principal), gateway)


@router.put("/settings/llm/engine-effort/{engine}")
async def put_engine_efforts(
    engine: str,
    body: EngineEffortsPut,
    principal: OwnerDep,
    settings: SettingsDep,
    store: SettingsStoreDep,
    gateway: LocalGatewayDep,
) -> LlmSettingsOut:
    """Set and clear several tier/task levels on `engine` at once (null clears)."""
    return await apply_engine_efforts(engine, body, settings, store, ctx_for(principal), gateway)


@router.put("/settings/llm/engine-replay/{engine}")
async def put_engine_replay(
    engine: str,
    body: EngineReplayIn,
    principal: OwnerDep,
    settings: SettingsDep,
    store: SettingsStoreDep,
    gateway: LocalGatewayDep,
) -> LlmSettingsOut:
    """Turn on or off showing `engine`'s model its own earlier thinking on each step."""
    return await apply_engine_replay(engine, body, settings, store, ctx_for(principal), gateway)


@router.put("/settings/llm/engine-effort/{engine}/{scope}/{key}")
async def put_engine_effort(
    engine: str,
    scope: str,
    key: str,
    body: EngineEffortIn,
    principal: OwnerDep,
    settings: SettingsDep,
    store: SettingsStoreDep,
    gateway: LocalGatewayDep,
) -> LlmSettingsOut:
    """Set one task's or tier's level on `engine` (scope `task` or `tier`)."""
    one = _one_engine_effort(scope, key, body.effort)
    return await apply_engine_efforts(engine, one, settings, store, ctx_for(principal), gateway)


@router.delete("/settings/llm/engine-effort/{engine}/{scope}/{key}")
async def delete_engine_effort(
    engine: str,
    scope: str,
    key: str,
    principal: OwnerDep,
    settings: SettingsDep,
    store: SettingsStoreDep,
    gateway: LocalGatewayDep,
) -> LlmSettingsOut:
    """Clear one task's or tier's level on `engine`; clearing one that is not set is a no-op."""
    one = _one_engine_effort(scope, key, None)
    return await apply_engine_efforts(engine, one, settings, store, ctx_for(principal), gateway)
