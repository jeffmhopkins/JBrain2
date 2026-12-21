"""Which role a call on a pooled model runs as, and how much of the pool it may use.

Flash-Next and Qwen4 serve one shared `--kv-unified` pool to `KvPool.n_slots` slots
(FLASH_NEXT_ENGINE_PLAN §4a). Slots are prefix caches, not concurrency: each keeps the last
prompt it ran warm. Since the warm slot pool (docs/plans/WARM_SLOT_POOL_PLAN.md, owner
2026-12-06) slots FLOAT: no role owns a slot id. The api's disk store keeps a slot map
(`jbrain.llm.slot_map`) and places every call by role and conversation key: a role with one
stable prefix keeps a warm bare copy of it in some slot, a keyed conversation keeps the slot
it started in, and idle conversations are released oldest-first. A role comes from the task
name — except `agent.turn`, which the interactive chat and every background agent share, so
those callers name their role explicitly (`role_for`'s override).

Each role carries a cap (prompt + output), which is the cap of whichever slot it occupies.
Caps are not reservations: they add up to more than the pool, because most slots hold small
prompts most of the time. What keeps the pool from filling is the router's pool guard, which
frees idle slots (conversations oldest-first, then warm slots by `eviction_rank`) before a
call would overrun the pool — never silently in the engine's own order.

Imports nothing from `local_catalog`, which embeds `FLASH_NEXT_POOL`, so there is no cycle.
"""

import dataclasses
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, TypedDict

from jbrain.llm import prefill
from jbrain.llm.errors import LlmContextOverflowError
from jbrain.llm.types import (
    AssistantMessage,
    LlmMessage,
    LlmTool,
    ToolResultMessage,
    UserMessage,
    replayed_steps,
)

# No single sequence may exceed what the model was trained on, whatever the pool holds.
FLASH_NEXT_CTX_TRAIN: Final = 262_144


class SlotRole(StrEnum):
    INTERACTIVE = "interactive"  # jerv: the chat and omnibox turns, and the warm prime
    INGEST = "ingest"  # note analysis and extraction: disambiguate, adjudicate, OCR, captions
    SCHEDULED = "scheduled"  # scheduled tasks, plan continuations, jmolt night, daily briefing
    RESEARCH = "research"  # sub-agents and deep research
    JCODE = "jcode"  # the jcode proxy
    WORKSHOP = "workshop"  # wiki, note conversations, guided intake, video summaries
    PET = "pet"  # the jpanel kid pet
    SMALL = "small"  # titles, triage, one-shot vision reads, probes; the pet's overflow
    BROWSE = "browse"  # the browse sub-agent's steps (one run at a time)
    GROWBOT = "growbot"  # the desk robot's creature (api/growbot_llm.py)


@dataclass(frozen=True)
class RoleReservation:
    role: SlotRole
    cap_tokens: int
    # Lower is freed first among warm slots when the pool guard needs cells, and only after
    # every idle conversation slot. The interactive prefix is the costliest to lose (a ~29k
    # persona the owner waits on), so it goes last.
    eviction_rank: int
    label: str
    # The role sends one prefix whatever the caller, so a warm bare copy of it is worth a
    # standing slot (the slot map's warm state; `WARM_SLOT_POOL_PLAN.md` §2). Roles whose
    # prefix varies per caller (research, browse, jcode, small) start each call in a free
    # or reclaimed slot instead.
    stable_prefix: bool = False


@dataclass(frozen=True)
class KvPool:
    """One `--kv-unified` pool, its slot count, and the roles that share its slots."""

    n_ctx: int
    reservations: tuple[RoleReservation, ...]
    # llama-server's `-np`: fixed at launch, independent of the roles (slots float).
    n_slots: int
    ctx_train: int = FLASH_NEXT_CTX_TRAIN
    # The pool sizes an operator may pick without a release (`resized`); `n_ctx` is the default.
    # Empty = fixed. Kept to sizes measured or worth measuring on the box, never free-form: a
    # unified pool allocates every cell at load, so a typo here is a load the guard aborts.
    cell_choices: tuple[int, ...] = ()
    # Sizes taken only from the debug console, to measure what loads (owner, 2026-12-07); never
    # offered in the PWA's picker (which lists `cell_choices`), since one that aborts at load
    # takes chat down until it is reverted.
    trial_cells: tuple[int, ...] = ()
    # Larger `-np` counts an operator may serve without a release, to measure what loads on the
    # box (owner, 2026-12-07: "try multiple kvs and slots"). Only ABOVE `n_slots`: the router
    # places in `0..n_slots-1` whatever is served, so a larger live count leaves the extra slots
    # idle and never wraps a pinned id, while a smaller one would (`layout_matches`). A measured
    # count is adopted by raising `n_slots` in code, which puts every slot to work.
    slot_choices: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        if self.cell_choices and self.n_ctx not in self.sizes:
            raise ValueError("the default pool size must be one of its choices")
        if set(self.trial_cells) & set(self.cell_choices):
            raise ValueError("a trial size is not also an offered choice")
        if any(n <= self.n_slots for n in self.slot_choices):
            raise ValueError("a slot choice must be above the pool's slot count")
        roles = [r.role for r in self.reservations]
        if len(set(roles)) != len(roles):
            raise ValueError("each role appears once")
        ranks = [r.eviction_rank for r in self.reservations]
        if len(set(ranks)) != len(ranks):
            raise ValueError("eviction ranks must be distinct")
        # Every stable role may hold a warm slot while one call of each other role runs.
        if self.n_slots < len(self.reservations):
            raise ValueError("a pool needs at least one slot per role")
        for r in self.reservations:
            if not 0 < r.cap_tokens <= min(self.ctx_train, self.n_ctx):
                raise ValueError(f"{r.role} cap {r.cap_tokens} exceeds the trained context")

    def reservation(self, role: SlotRole) -> RoleReservation:
        for r in self.reservations:
            if r.role == role:
                return r
        raise KeyError(role)

    def cap(self, role: SlotRole) -> int:
        return self.reservation(role).cap_tokens

    @property
    def max_cap(self) -> int:
        """What a slot holding no known role is charged at most: the largest role cap."""
        return max(r.cap_tokens for r in self.reservations)

    def stable(self, role: SlotRole) -> bool:
        return self.reservation(role).stable_prefix

    def resized(self, cells: int | None) -> "KvPool":
        """This pool at a saved size, or unchanged when `cells` is not one of its choices.

        The saved size rides in the per-model context-window override map (catalog id ->
        tokens), which for a pooled model has no other meaning. Anything else stored there (F2
        saved per-sequence windows before the pool existed) reads as the default rather than
        re-sizing the pool to a number nobody chose for it."""
        if cells is None or cells == self.n_ctx or cells not in self.sizes:
            return self
        return dataclasses.replace(self, n_ctx=cells)

    @property
    def sizes(self) -> tuple[int, ...]:
        """Every pool size that may be served: the offered choices and the trials."""
        return self.cell_choices + self.trial_cells

    def served_slots(self, saved: int | None) -> int:
        """The `-np` served given the operator's saved count: a slot choice, else `n_slots`.
        The count rides in the per-model parallel-slots map, as the size rides in windows."""
        return saved if saved in self.slot_choices else self.n_slots


# Floating slots over one shared pool (WARM_SLOT_POOL_PLAN). A slot reserves no cells: the pool's
# size is `n_ctx` whatever the count, and its context checkpoints are host-only (booked per slot
# in `local_catalog._checkpoints_gb`). The owner asked for 20 (2026-12-06), but on the box
# (2026-12-07) Qwen4's 2M pool aborted at load with `-np 20` — "pre-allocated tensor
# (cache_idx_k_l3) in a buffer (Vulkan0) that cannot run the operation (SET_ROWS)", the same
# sparse-attention indexer buffer limit a 3M pool hits at 11 — so Flash-Next stays at the eleven
# that load; Qwen4's own measured count is `QWEN4_POOL_SLOTS`. `-np` is in the disk store's
# fingerprint, so any change orphans saved prefix and conversation files once.
POOL_SLOTS: Final = 11
# 512k cells by default, not the 1M first shipped: a unified pool allocates all its cells at
# load, and on the box the 1M load drove host free memory to 5.3 GB, under the load guard's
# 6 GB floor, so it was aborted every time. 512k is the 2 x 262k size F2 measured loading cleanly
# (74.2 GiB). 1M stays selectable without a release (FLASH_NEXT_ENGINE_PLAN §3a): that abort
# was page cache from the mmap load, which `--load-mode none` and the range-aware drop
# (local_weights) now take away, so it earns another measured attempt from the debug console.
FLASH_NEXT_POOL_CELLS: Final = (524_288, 1_048_576)
FLASH_NEXT_POOL: Final = KvPool(
    n_ctx=524_288,
    n_slots=POOL_SLOTS,
    cell_choices=FLASH_NEXT_POOL_CELLS,
    reservations=(
        # jerv: the first stable-prefix role. Its warm slot and its conversations generalize
        # the chat pair (owner, 2026-10-06), which kept one of each in two fixed slots.
        RoleReservation(SlotRole.INTERACTIVE, 262_144, 9, "jerv chat", stable_prefix=True),
        RoleReservation(SlotRole.INGEST, 131_072, 7, "Ingest and analysis", stable_prefix=True),
        # Its calls vary per task, but the keeper keeps jerv's prefix restored in a warm slot
        # of this role (`warm_keeper.DISK_RESTORED_ROLES`): plan steps and the daily briefing
        # send jerv's prompt from the worker, where no router restore runs.
        RoleReservation(SlotRole.SCHEDULED, 262_144, 6, "Scheduled tasks", stable_prefix=True),
        RoleReservation(SlotRole.RESEARCH, 262_144, 4, "Research and sub-agents"),
        RoleReservation(SlotRole.JCODE, 262_144, 5, "jcode"),
        RoleReservation(SlotRole.WORKSHOP, 131_072, 3, "Wiki, notes, intake", stable_prefix=True),
        RoleReservation(SlotRole.PET, 32_768, 2, "Kid pet", stable_prefix=True),
        RoleReservation(SlotRole.SMALL, 65_536, 0, "Small prompts"),
        # Research-sized cap, though a browse prompt compacts at ~24k (agent/browse.py). Freed
        # early: its prefix is worth something only while a run is going.
        RoleReservation(SlotRole.BROWSE, 131_072, 1, "Browser agent"),
        # The desk robot's creature (docs/plans/GROWBOT_PLAN.md G1). A turn is ~9k tokens of
        # prompt, up to ~16k of the day's talk and the looks he has kept since his last dream,
        # ~45k in all, so a pet-sized cap doubled for the images. The owner gave it priority
        # (2026-11-11): his warm slot is freed only after every other role's but jerv's.
        RoleReservation(SlotRole.GROWBOT, 65_536, 8, "GrowBot", stable_prefix=True),
    ),
)

# Qwen4-35B-A3B on the same engine (FLASH_ENGINE_QWEN4_MTP_PLAN): the SAME slots, roles
# and eviction order — owner, 2026-12-05: "keep the slots the same as now, just a different
# model" — over a larger pool, which the owner also asked for ("ok with increasing context since
# it can do 1M"). Trained to 1M, so no sequence is held to Flash-Next's 262k; its KV per cell is
# ~5/6 of Flash-Next's (10 attention layers to 12), so 1M cells cost about what Flash-Next's
# 512k + 1M-choice planning assumed.
#
# Then (owner, 2026-12-05, "we have the RAM"): jerv's chat goes to the trained 1M, and
# the pool grows toward 80-90 GB. 2M is the ceiling on this box: a 3M pool aborts at load
# (2026-12-05, every attempt) on Vulkan with "pre-allocated tensor (cache_idx_k_l3) in a buffer
# that cannot run the operation (SET_ROWS)" — the sparse-attention indexer's key cache outgrows
# what one Vulkan buffer can address. Measured: 44.5 GB GTT at 1M cells, 61.8 GB at 2M. The
# only choice is 2M: a pool holds its largest cap (KvPool's check), and 1M is also the catalog
# `context_window`, which the footprint readers pass when nothing is saved
# (`windows.get(id, context_window)`) — a 1M choice would price an unsaved pool at 1M.
QWEN4_CTX_TRAIN: Final = 1_048_576
QWEN4_POOL_CELLS: Final = (2_097_152,)
# Slot counts above the served fourteen are TRIALS (owner, 2026-12-07: "ideally 3 million and
# 20 or 25"): each is set from the debug console to see whether it loads, reverted by the
# same call with null. Both aborts above were the same indexer buffer, whose size this note can
# only guess at, so the shapes are measured rather than reasoned about.
# No trial sizes at fourteen slots: 2.5M x 14 and 3M x 14 are both past the limit measured
# below, so a saved one could only abort a load. `KvPool.trial_cells` stays for the next model.
QWEN4_POOL_TRIAL_CELLS: Final[tuple[int, ...]] = ()
# Measured on the box from the debug console (2026-12-07): the indexer buffer limit is in the
# pool's cells TIMES its slots, which must stay under about 30M. 2M x 14 and 2.5M x 11 load;
# 2M x 16, 2M x 20, 3M x 11 and 3M x 20 abort. The owner took 2M x 14: three more warm slots at
# the same pool. Flash-Next keeps eleven, since its larger count is unmeasured. The trials above
# fourteen stay for a driver that lifts the limit. Unlike a trial size, a slot trial is only ever
# typed into the debug console to try a load and is reverted by the same call; none was saved on
# the box when fourteen was adopted (both PUTs were cleared after the measurements).
QWEN4_POOL_SLOTS: Final = 14
QWEN4_POOL_SLOT_CHOICES: Final = (16, 20, 25)
# The agent turns the owner reads get Qwen4's larger windows: the chat, the scheduled role
# (a chat's plan steps continue there, so a 1M chat showed a 262k meter the moment its plan took
# over, owner 2026-12-05) and code mode at the trained 1M; the research sub-agents at 512k
# (owner: "make research slots 500k"), since a fan runs several at once. A cap only bounds one
# sequence; none reserves cells, and the pool guard frees slots in eviction order when the 2M
# runs short.
QWEN4_SLOT_CAPS: Final[Mapping[SlotRole, int]] = {
    SlotRole.INTERACTIVE: QWEN4_CTX_TRAIN,
    SlotRole.SCHEDULED: QWEN4_CTX_TRAIN,
    SlotRole.JCODE: QWEN4_CTX_TRAIN,
    SlotRole.RESEARCH: 524_288,
}
QWEN4_POOL: Final = dataclasses.replace(
    FLASH_NEXT_POOL,
    n_ctx=2_097_152,
    n_slots=QWEN4_POOL_SLOTS,
    ctx_train=QWEN4_CTX_TRAIN,
    cell_choices=QWEN4_POOL_CELLS,
    trial_cells=QWEN4_POOL_TRIAL_CELLS,
    slot_choices=QWEN4_POOL_SLOT_CHOICES,
    reservations=tuple(
        dataclasses.replace(r, cap_tokens=QWEN4_SLOT_CAPS.get(r.role, r.cap_tokens))
        for r in FLASH_NEXT_POOL.reservations
    ),
)

# Qwen4 on the Gufo engine (GUFO_ENGINE_PLAN §4 "Pool shape"): the same roles and caps over
# fourteen sessions, but a pool Gufo shares by demand-mapped pages rather than llama.cpp's
# allocated cells, so its size is an owner choice among three (§3: with the weights it is one of
# the two largest costs on the box). Its per-request context (1M) is kept apart from the pool
# size: an unsaved pool is priced at `n_ctx`, never at the context window
# (`LocalModel.default_window`). 2.5M and 3M came with the RAM cache's removal (owner,
# 2026-12-21): its 16 GiB is about 1.3M tokens of q8_0 pool, so 3M costs about what 1.5M and
# the cache did. The ceiling is memory alone: patch 0001 sizes the pool, and Vulkan's
# cells-times-slots limit (the Pooled engine's 2M) does not apply to Gufo.
GUFO_QWEN4_POOL_CELLS: Final = (1_048_576, 1_572_864, 2_097_152, 2_621_440, 3_145_728)
GUFO_QWEN4_POOL: Final = dataclasses.replace(
    QWEN4_POOL,
    cell_choices=GUFO_QWEN4_POOL_CELLS,
    trial_cells=(),
    slot_choices=(),
)

# Flash-Next on the Gufo engine (GUFO_ENGINE_PLAN G7): the Pooled engine's roles, caps and
# eleven sessions, over a much smaller pool. Its ~80 GiB of resident weights leave room for
# little K/V, and Gufo keeps Flash-Next's cache at F16 (patch 0004 refuses q8_0 for any shape but
# Qwen4's). The pool must hold one full 262,144-token context (patch 0001), so that is the
# floor and the default; 512k is the most that fits beside the weights and Gufo's RAM cache.
GUFO_FLASH_NEXT_POOL_CELLS: Final = (262_144, 393_216, 524_288)
GUFO_FLASH_NEXT_POOL: Final = dataclasses.replace(
    FLASH_NEXT_POOL,
    n_ctx=262_144,
    cell_choices=GUFO_FLASH_NEXT_POOL_CELLS,
    trial_cells=(),
    slot_choices=(),
)

# The role a task lands in when its caller names none. `agent.turn` defaults to the interactive
# slot: the chat is its one caller that cannot name itself (the AgentLoop default), so every
# background caller must pass its own role, or it evicts jerv's prefix.
TASK_ROLES: Final[Mapping[str, SlotRole]] = {
    "agent.turn": SlotRole.INTERACTIVE,
    "entity.disambiguate": SlotRole.INGEST,
    "fact.adjudicate": SlotRole.INGEST,
    "correction_note.extract": SlotRole.INGEST,
    "vision.ocr": SlotRole.INGEST,
    "vision.caption": SlotRole.INGEST,
    "emr.pathology_diagnosis": SlotRole.INGEST,
    "intake.materialize": SlotRole.WORKSHOP,
    "video.summarize": SlotRole.WORKSHOP,
    "wiki.rewrite": SlotRole.WORKSHOP,
    "wiki.ground": SlotRole.WORKSHOP,
    "wiki.lint.contradiction": SlotRole.WORKSHOP,
    "wiki.lint.stale": SlotRole.WORKSHOP,
    # A one-shot image read with no reusable prefix: in the interactive slot it would overwrite
    # the live conversation between tool rounds.
    "agent.vision": SlotRole.SMALL,
    "research.title": SlotRole.SMALL,
    "session.title": SlotRole.SMALL,
    "music.title": SlotRole.SMALL,
    "music.lyrics": SlotRole.SMALL,
    "agent.script_repair": SlotRole.SMALL,
    # The browse sub-agent's own slot: its pages never enter jerv's interactive prefix, and a
    # research agent's turn never evicts a run mid-way (docs/plans/BROWSER_AGENT_PLAN.md B1).
    "browse.step": SlotRole.BROWSE,
    # The nightly tool-use review shares the background slot with scheduled tasks and jmolt,
    # never jerv's: a week of transcripts must not evict the chat's primed prefix.
    "agent.tool_review": SlotRole.SCHEDULED,
    "triage.classify": SlotRole.SMALL,
    "pet.turn": SlotRole.PET,
    "pet.thought": SlotRole.PET,
    "pet.statue": SlotRole.PET,
}

# Unknown names (debug routes, a task added without a row) get a big cap in a slot whose prefix
# is cheap to lose, rather than a refusal.
UNKNOWN_TASK_ROLE: Final = SlotRole.WORKSHOP
JCODE_ROLE: Final = SlotRole.JCODE
GROWBOT_ROLE: Final = SlotRole.GROWBOT
WARM_ROLE: Final = SlotRole.INTERACTIVE
PROBE_ROLE: Final = SlotRole.SMALL

# What one image costs against a cap: the projector's tokens per image at the catalog floor and
# above. Images are not in the character estimate (`prompt_chars`), so they are charged flat.
IMAGE_TOKENS_CHARGE: Final = 4096
# The engine samples video at this rate server-wide (Flash-Next's `--video-fps` is rendered
# from it) and merges each two consecutive frames into one image's tokens. Unknown length is
# charged as the longest clip sent natively, so an unprobed video never under-books its slot.
VIDEO_FPS: Final = 1.0
VIDEO_UNKNOWN_SECONDS: Final = 60.0
# Where a native video call runs. A minute's charge (~127k) leaves the 128k workshop cap no room
# for the transcript and the answer, so it takes a 256k role. The scheduled role's prefix is the
# cheapest of those to lose (its runs are periodic and re-prefill anyway), and a keyless call
# runs in its role's warm slot, so the clip stays cached there for a follow-up question.
NATIVE_VIDEO_ROLE: Final = SlotRole.SCHEDULED
# A clamp that would leave less output than this refuses instead — a reply cut to a few hundred
# tokens is a worse failure than a clear "too long for its slot".
MIN_CLAMPED_OUTPUT: Final = 1024


def role_for(task: str, override: SlotRole | None = None) -> SlotRole:
    if override is not None:
        return override
    return TASK_ROLES.get(task, UNKNOWN_TASK_ROLE)


class SlotPin(TypedDict, total=False):
    slot_role: SlotRole


def slot_pin(role: SlotRole | None) -> SlotPin:
    """The `slot_role` keyword for a router call, or none when no role is named — so a caller
    that names none (and a test fake without the keyword) sees the call exactly as before."""
    return {"slot_role": role} if role is not None else {}


class ExactPin(TypedDict, total=False):
    slot_role: SlotRole
    exact_slot: int


def exact_pin(role: SlotRole, slot: int | None) -> ExactPin:
    """The keywords that pin a router call to one chosen slot instead of placing it — the
    keeper priming a slot it claimed itself. Without a slot only the role is named, so a router
    fake without the keyword sees the old call."""
    pin: ExactPin = {"slot_role": role}
    if slot is not None:
        pin["exact_slot"] = slot
    return pin


class ConversationPin(TypedDict, total=False):
    conversation_key: str
    chat_key: str


def conversation_pin(key: str | None, chat_key: str | None = None) -> ConversationPin:
    """The conversation keywords for a router turn. `conversation_key` names the chat whose
    state the disk store may save and restore (FLASH_NEXT F4c) — only a chat that cannot hold
    firewalled data has one. `chat_key` names EVERY chat, for placement alone: the slot map
    keeps the slot holding its live cache for it. It never leaves RAM. Each is absent when
    there is none, for the same reason as `slot_pin`."""
    pin: ConversationPin = {}
    if key:
        pin["conversation_key"] = key
    if chat_key:
        pin["chat_key"] = chat_key
    return pin


def layout_matches(pool: KvPool, slots: Sequence[object]) -> bool:
    """Whether a live `/slots` read is this pool's layout. A server still on a pre-pool config
    (fewer slots, until the next re-stamp) WRAPS an `id_slot` past its count onto some other
    slot with no error, so nothing is pinned unless this holds. A trial count above the pool's
    (`KvPool.slot_choices`) matches too: every id placed is below it, so none can wrap."""
    return len(slots) == pool.n_slots or len(slots) in pool.slot_choices


class SlotCapError(LlmContextOverflowError):
    """A call's prompt plus output would exceed its slot's cap. A context overflow to every
    caller (the chat already renders `context_overflow`), raised before anything is sent.
    Carries sizes only, never prompt text."""

    def __init__(self, role: SlotRole, *, cap: int, prompt_tokens: int, max_tokens: int) -> None:
        super().__init__(
            f"{role} slot holds {cap} tokens; this call needs ~{prompt_tokens} prompt + "
            f"{max_tokens} output"
        )
        self.role = role
        self.cap = cap
        self.prompt_tokens = prompt_tokens
        self.max_tokens = max_tokens


@dataclass(frozen=True)
class SlotAdmission:
    role: SlotRole
    cap: int
    max_tokens: int
    clamped: bool


def admit(
    pool: KvPool,
    role: SlotRole,
    *,
    prompt_tokens: int,
    max_tokens: int,
) -> SlotAdmission:
    """Fit a call into its role's cap: unchanged when it fits, output clamped when only the
    output overruns and enough of it survives, else `SlotCapError`."""
    r = pool.reservation(role)
    room = r.cap_tokens - prompt_tokens
    if max_tokens <= room:
        return SlotAdmission(role, r.cap_tokens, max_tokens, clamped=False)
    if room >= max(MIN_CLAMPED_OUTPUT, max_tokens // 4):
        return SlotAdmission(role, r.cap_tokens, room, clamped=True)
    raise SlotCapError(role, cap=r.cap_tokens, prompt_tokens=prompt_tokens, max_tokens=max_tokens)


def video_tokens_charge(seconds: float | None) -> int:
    """One clip's charge: each merged frame pair is sized like an image. ffmpeg's fps filter
    can emit one frame past `seconds x fps` (61 for a minute at 1 fps), so one is added."""
    span = VIDEO_UNKNOWN_SECONDS if seconds is None or seconds <= 0 else seconds
    return math.ceil((span * VIDEO_FPS + 1) / 2) * IMAGE_TOKENS_CHARGE


def estimate_prompt_tokens(
    served_model: str, *, chars: int, n_images: int = 0, video_tokens: int = 0
) -> int:
    return (
        int(prefill.estimate_tokens(served_model, chars))
        + n_images * IMAGE_TOKENS_CHARGE
        + video_tokens
    )


def _ints(manifest: Mapping[object, object], key: str) -> list[object]:
    value = manifest.get(key)
    return list(value) if isinstance(value, Sequence) and not isinstance(value, str) else []


def pool_shape(
    manifest: Mapping[str, object], saved: int | None = None, saved_slots: int | None = None
) -> tuple[int, int] | None:
    """(n_ctx, n_slots) of a catalog entry read back from its `asdict` manifest, or None for an
    entry without a pool. `saved` is the operator's stored size, honored only when it is one of
    the entry's sizes (`KvPool.sizes`), the same rule as `KvPool.resized`; `saved_slots` likewise
    only when one of its `slot_choices` (`KvPool.served_slots`)."""
    pool = manifest.get("kv_pool")
    if not isinstance(pool, Mapping):
        return None
    n_slots = pool.get("n_slots")
    n_ctx = pool.get("n_ctx")
    if not isinstance(n_ctx, int) or not isinstance(n_slots, int):
        return None
    if saved is not None and saved in _ints(pool, "cell_choices") + _ints(pool, "trial_cells"):
        n_ctx = saved
    if saved_slots is not None and saved_slots in _ints(pool, "slot_choices"):
        n_slots = saved_slots
    return n_ctx, n_slots


def tool_call_chars(name: str, arguments: object) -> int:
    """A tool call's name and arguments, which OpenAI bodies carry as a JSON string."""
    rendered = arguments if isinstance(arguments, str) else json.dumps(arguments, default=str)
    return len(name) + len(rendered)


def tool_schema_chars(name: str, description: str, schema: object) -> int:
    return len(name) + len(description) + len(json.dumps(schema, default=str))


def prompt_chars(
    system: str,
    messages: Sequence[LlmMessage],
    tools: Sequence[LlmTool],
    *,
    replay_model: str = "",
) -> int:
    """Roughly how much text this turn puts in front of the model, in characters.

    The input to `prefill`'s token estimate, so it wants to be proportional to the real
    prompt rather than exactly equal to it — a constant factor washes out in the calibration
    (`prefill.calibrate`), a MISSING TERM does not. Hence tools and tool results are counted:
    on this box the rendered tool schemas are the bulk of a primed prefix (27,787 tokens
    measured), and a turn deep in a tool loop is mostly its own transcript.

    Images are counted as their encoded size deliberately not at all: a vision model prices
    them per tile, not per byte, so their characters would swamp the estimate.

    `replay_model` mirrors the adapter's replay to a preserving model (`replayed_steps`):
    every step's thinking goes back into the prompt, earlier turns' included, and a deep tool
    loop's traces can outweigh its transcript — left out, the pool guard would book a slot
    short."""
    total = len(system)
    replayed = replayed_steps(messages, replay_model)
    for index, message in enumerate(messages):
        if isinstance(message, UserMessage):
            total += len(message.text)
        elif isinstance(message, AssistantMessage):
            total += len(message.text) + sum(
                tool_call_chars(call.name, call.arguments) for call in message.tool_calls
            )
            if index in replayed:
                total += len(message.reasoning)
        elif isinstance(message, ToolResultMessage):
            total += sum(len(str(result.content)) for result in message.results)
    for tool in tools:
        total += tool_schema_chars(tool.name, tool.description, tool.input_schema)
    return total


def image_count(messages: Sequence[LlmMessage]) -> int:
    return sum(len(m.images) for m in messages if isinstance(m, UserMessage)) + sum(
        len(r.images) for m in messages if isinstance(m, ToolResultMessage) for r in m.results
    )


def message_video_tokens(messages: Sequence[LlmMessage]) -> int:
    """The charge for every clip riding the conversation: jerv's inline videos and the clips
    `watch_video` returned."""
    return sum(
        video_tokens_charge(v.seconds)
        for m in messages
        if isinstance(m, UserMessage)
        for v in m.videos
    ) + sum(
        video_tokens_charge(v.seconds)
        for m in messages
        if isinstance(m, ToolResultMessage)
        for r in m.results
        for v in r.videos
    )
