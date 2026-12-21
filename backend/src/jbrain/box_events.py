"""The box's own account of what it is doing to the GPU — model loads, evictions, renders.

The vitals detail surface plots GPU busy % beside a roster of agent turns, and the two
routinely disagree: the trace sits pinned at 94% with nothing in the roster, because the
heaviest work this box does is not a turn. Loading gpt-oss-120b reads tens of GB into
unified memory and pins the iGPU for the better part of a minute; the eviction that made
room for it freed whatever was resident; an image render takes the whole pool. The screen
could only say "the GPU is busy with something else" and leave the owner to guess which
something — this is the record that answers it, and, because a row is opened when the work
STARTS, it answers during the spike ("loading oss120b…") rather than only after.

A TABLE (`app.box_events`, migration 0167), not the in-memory ring the GPU samples use
(jbrain.vitals_ring), because this record has to be CROSS-PROCESS. The api and the worker
each build their own gateway and residency coordinator and each load models, so a
process-local ring would show the owner whichever half happened to run in the process
serving the page — and the confusing loads (a deferred transcription, an ingest) are
mostly the worker's. Volume is a handful of rows an hour, pruned at a day.

Best-effort in the strongest sense: this is a NARRATION of work, never part of it. Every
write swallows its own failure, so a database hiccup can cost a model load one round trip
but can never fail one, and nothing here is ever awaited for its result.

The writer is ambient (module-level `configure`, like the prompt capture) because its call
sites are deep inside `jbrain.llm.local_gateway` — an HTTP client that has no session, no
request, and no business acquiring either. The readers take their maker explicitly, the
ordinary way.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Protocol, cast

import structlog
from sqlalchemy import text

from jbrain.db.session import SessionContext, scoped_session

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

log = structlog.get_logger()

# Event kinds. Free text in the column (a new kind must never need a migration), named
# here so the writers and the surface agree on the spelling.
MODEL_LOAD = "model_load"
MODEL_UNLOAD = "model_unload"
IMAGE_RENDER = "image_render"
# A local turn eating its prompt. Recorded for the same reason a load is: it pins the iGPU for
# tens of seconds with nothing in the agent roster to explain the spike — the priming prefill a
# load ends with was MEASURED at 118 s of a 198 s load. Only opened for a turn that has already
# been silent long enough to count as prefill (`llm.prefill`), so a box answering normally
# writes none of these.
PREFILL = "prefill"
# The gateway config could not be re-stamped, so llama-swap is serving flags that no longer
# match the saved settings. Surfaced because the re-stamp now happens ONCE, immediately before
# a load (llm.local_gateway._config_regen) instead of on every settings PUT: the old code got a
# retry on the operator's next edit, this one does not, and a model that quietly loads with
# stale flags is exactly the kind of thing that reads as "the model is behaving oddly" weeks
# later. Never fails the load — the model still starts, just not at the settings the meter shows.
GATEWAY_CONFIG_STALE = "gateway_config_stale"
# The reservation ledger would have refused a load that in fact went ahead — its verdict while
# it is in shadow (jbrain.llm.ledger, docs/plans/LOCAL_MODEL_LEDGER_PLAN.md L2a). This is the
# ONLY evidence L2b can be decided on, so it must not live in a log line: the owner runs this
# box remotely with no terminal, and "grep the container logs" is not a thing they can do. It
# rides the surface they already read, timestamped next to the load it disagreed with.
#
# Every one of these is a QUESTION, not a fault: either the box really was too full and the
# live gate let a load through it should not have, or the declaration over-predicts and the
# ledger would have refused something safe. Which one it is decides whether L2b ships.
LEDGER_SHADOW_REFUSAL = "ledger_shadow_refusal"

# Its authoritative twin: a refusal the ledger ENFORCED, once out of shadow. It exists because
# the shadow event above was recorded BELOW the enforcing-mode early return, so the box
# narrated only the refusals it did not act on and would have fallen silent at the flip —
# exactly when a refusal starts costing the owner a load. Same surface, same reason.
LEDGER_REFUSAL = "ledger_refusal"

# A background job the box gave up on because the model it needs cannot fit. Distinct from the
# two above: those are the verdict, this is the CONSEQUENCE, and it is the only trace of it the
# owner has. A directly-enqueued job (an OCR pass, a note analysis) has no run step, so its
# failure otherwise exists only in `app.jobs.last_error`, which no owner surface projects.
JOB_REFUSED_NO_ROOM = "job_refused_no_room"

# A background job failed for good because its prompt plus output overruns the cap of the
# slot its task is pinned to on a pooled model (jbrain.llm.slot_roles). Same reason to be a
# row as the one above: it is the only trace the owner gets.
JOB_TOO_LONG_FOR_SLOT = "job_too_long_for_slot"

# The jerv prompt cache moving between a slot and disk (jbrain.llm.kv_prefix): a save is
# rare (once per prefix change), a restore is the ~2 s that replaced a ~60 s prefill —
# both owner-visible because the wait they explain lands on the owner's own turn.
KV_PREFIX_SAVED = "kv_prefix_saved"
KV_PREFIX_RESTORED = "kv_prefix_restored"

# A local engine switch (jbrain.llm.engine_switch) reached its outcome — switched (`ok`), or
# rolled back / failed (`failed`) with the reason. The owner's history and banner for a switch
# that ran in the background while the GPU went quiet and then busy again.
ENGINE_SWITCH = "engine_switch"

# A request that pinned a slot (`id_slot`, a `/slots/{i}?action=` call) went out to an engine
# that hands out its own sessions (Gufo). Expected never; the debug console counts these
# (jbrain.llm.pin_audit).
SLOT_PIN_ON_UNPINNED_ENGINE = "slot_pin_on_unpinned_engine"

# How long rows are kept. The surface's widest window is fifteen minutes; a day gives the
# debug console something to read back after the fact without the table ever mattering.
RETENTION = timedelta(days=1)

# A row still open after this is not running any more — the process that opened it died
# mid-load (or was restarted under it). Reported as `stale`, never as still loading: a
# screen that says "loading oss120b…" forever is a worse lie than admitting we stopped
# watching. Comfortably past the slowest real load (a cold 80B, ~2 minutes).
STALE_AFTER = timedelta(minutes=10)

_DETAIL_MAX = 200

# See `_write`: a narration write may never outlive the work it narrates.
_WRITE_TIMEOUT_SECONDS = 5.0

# The writer's ambient wiring: set once per process at startup, absent everywhere else
# (tests, the CLI, a one-shot script), where every write is a silent no-op.
_maker: async_sessionmaker[AsyncSession] | None = None
_source = ""

# The owner-kind context every write runs under. Host telemetry is owner-only, and both
# writers (the api's request paths and the worker's jobs) are the owner's own machinery.
_CTX = SessionContext(principal_id="box", principal_kind="owner")

# WHY the current work is happening, set by whichever caller knows. The gateway client
# records the load and the unload, but only the caller knows that this unload is "making
# room for gpt-oss-120b" and that load is "restoring what an image render displaced" —
# which is the whole difference between a log and an explanation. A ContextVar rather than
# a parameter so the reason rides through the `LocalGateway` protocol without widening it:
# a load reason threaded as an argument would have to appear on the protocol, and every
# structural test fake would have to grow it.
_reason: ContextVar[str] = ContextVar("box_event_reason", default="")

# The row `span` currently has open, so `progress` can find it without being handed an id.
# Same argument as `_reason` above: the progress callback is created deep inside the load
# path (`llm.local_gateway._load_and_warm`, which is where the projection and the device
# baseline both live) while the row is opened one frame out, in `load`. Threading a handle
# between them would put a narration parameter on every function in between.
_open_row: ContextVar[uuid.UUID | None] = ContextVar("box_event_row", default=None)


def configure(maker: async_sessionmaker[AsyncSession], *, source: str) -> None:
    """Wire the writer for this process. `source` names it ("api" / "worker") so a
    mystery load can be traced to the half of the box that caused it."""
    global _maker, _source
    _maker = maker
    _source = source


def reset() -> None:
    """Unwire the writer (tests, shutdown) — every write goes back to a no-op."""
    global _maker, _source
    _maker = None
    _source = ""


@contextmanager
def because(reason: str) -> Iterator[None]:
    """Attribute the events recorded inside this block. See `_reason`."""
    token = _reason.set(reason)
    try:
        yield
    finally:
        _reason.reset(token)


def _clip(value: str) -> str:
    return value if len(value) <= _DETAIL_MAX else value[: _DETAIL_MAX - 1] + "…"


async def _write(sql: str, params: dict[str, Any]) -> None:
    """One narration write, which is allowed to fail and never allowed to raise.

    Bounded, because the callers are not free to wait. An eviction runs inside the box's
    cross-process advisory lock, so a write that blocked on an exhausted connection pool
    would hold that lock for the pool's own timeout — narration stalling the very load it
    is describing. A few seconds is orders of magnitude past a healthy insert and far short
    of mattering to a load that reads tens of GB."""
    if _maker is None:
        return
    try:
        async with asyncio.timeout(_WRITE_TIMEOUT_SECONDS):
            async with scoped_session(_maker, _CTX) as session:
                await session.execute(text(sql), params)
    except Exception:  # noqa: BLE001 — narration must never break the work it narrates
        log.warning("box_events.write_failed", exc_info=True)


# Two inserts rather than one with a nullable parameter, so every timestamp on a row comes
# from the SAME clock — the database's. An `ended_at` stamped in Python against an `at`
# stamped by Postgres can land a hair BEFORE it, which reads on screen as an event that
# finished before it started.
_INSERT_INSTANT = """
    INSERT INTO app.box_events (id, at, ended_at, kind, subject, detail, status, source)
    VALUES (:id, now(), now(), :kind, :subject, :detail, :status, :source)
"""

_INSERT_OPEN = """
    INSERT INTO app.box_events (id, at, ended_at, kind, subject, detail, status, source, ref)
    VALUES (:id, now(), NULL, :kind, :subject, :detail, 'running', :source, :ref)
"""

_SETTLE = """
    UPDATE app.box_events SET ended_at = now(), status = :status, detail = :detail
    WHERE id = :id
"""

# Guarded on `ended_at IS NULL` so a sample that lands after the row settled cannot reopen
# a finished load's percentage. The watchdog takes a final sample once the load returns,
# which races the settle by construction.
# `GREATEST` is the monotonic clamp, done in SQL rather than in the writer because the two
# publishers are in different frames (the sweep, then the warm-up's prefill) and a load can be
# narrated from either half of the box. MEASURED on 2026-08-20: one span published 0.841, then
# 0.434 nine seconds later — the load's own priming prefill finishes and `warm_keeper` starts a
# second one, so llama-server's per-task token counter restarts and the second prefill reads
# far below where the first ended. A bar that walks backwards is wrong whatever caused it, and
# the row is the one place both publishers meet.
# `read_tokens` is clamped with it, so a call re-issued mid-prefill never shows the two disagreeing.
# `prefill_tps` is NOT clamped that way, and is overwritten rather than kept: it is a speed, and
# the publisher (`llm.prefill.PrefillRate`) already holds its last reading between counter
# moves. A publish without one is a CURRENT "no prefill speed" — a restarted counter not yet
# timed, a weights read, a load's closing tick after its warm-up — and keeping the old value
# would show a finished prefill's speed as if it were still reading.
_PROGRESS = """
    UPDATE app.box_events SET progress = GREATEST(COALESCE(progress, 0), :progress),
        prefill_tps = :rate, prompt_tokens = :prompt, cached_tokens = :cached,
        read_tokens = GREATEST(read_tokens, :read)
    WHERE id = :id AND ended_at IS NULL
"""


@dataclass(frozen=True)
class PromptTokens:
    """A prompt being read, in the engine's own counts. `read` includes `cached`."""

    total: int
    cached: int
    read: int


class ProgressPublish(Protocol):
    """A lazy span's publish: the fraction done and, for a prefill, its speed in tokens/sec
    and its prompt's token counts, where the engine reports them."""

    async def __call__(
        self, fraction: float, rate: float | None = None, prompt: PromptTokens | None = None
    ) -> None: ...


def _progress_params(
    row: uuid.UUID, fraction: float, rate: float | None, prompt: PromptTokens | None = None
) -> dict[str, object]:
    return {
        "id": row,
        "progress": min(1.0, max(0.0, fraction)),
        "rate": rate if rate is not None and rate > 0 else None,
        "prompt": None if prompt is None else prompt.total,
        "cached": None if prompt is None else prompt.cached,
        "read": None if prompt is None else prompt.read,
    }


async def record(kind: str, subject: str, *, detail: str | None = None, status: str = "ok") -> None:
    """Record something that happened at an instant — an unload, a refusal. `detail`
    defaults to the ambient reason (`because`)."""
    await _write(
        _INSERT_INSTANT,
        {
            "id": uuid.uuid4(),
            "kind": kind,
            "subject": subject,
            "detail": _clip(detail if detail is not None else _reason.get()),
            "status": status,
            "source": _source,
        },
    )


@asynccontextmanager
async def span(kind: str, subject: str, *, detail: str | None = None) -> AsyncIterator[None]:
    """Record something that TAKES TIME, open for the duration.

    The open row is the point: it is what puts "loading oss120b…" on screen while the GPU
    is pinned, instead of a note explaining the spike a minute after it passed. The exit
    settles the row as `ok` or, if the body raised, `failed` with the error on it — and
    then re-raises, because a failed load is the caller's problem, not this module's.

    CancelledError is deliberately not settled — a load killed by a shutdown leaves its row
    open, and the reader ages it out as `stale` (STALE_AFTER). Awaiting a database write
    while the task is being canceled would be the wrong thing to try, and "we stopped
    watching" is the honest reading anyway."""
    row = uuid.uuid4()
    reason = detail if detail is not None else _reason.get()
    await _write(
        _INSERT_OPEN,
        {
            "id": row,
            "kind": kind,
            "subject": subject,
            "detail": _clip(reason),
            "source": _source,
            "ref": "",
        },
    )
    token = _open_row.set(row)
    try:
        yield
    except Exception as exc:
        await _write(
            _SETTLE,
            {"id": row, "status": "failed", "detail": _clip(f"{reason} {exc}".strip())},
        )
        raise
    finally:
        _open_row.reset(token)
    await _write(_SETTLE, {"id": row, "status": "ok", "detail": _clip(reason)})


@asynccontextmanager
async def lazy_span(
    kind: str, subject: str, *, detail: str | None = None, ref: str = ""
) -> AsyncIterator[tuple[ProgressPublish, Callable[[], Awaitable[None]]]]:
    """A `span` that only comes into existence if something is published to it.

    `span` opens its row up front, which is right for work we know is happening the moment we
    start it. Prefill is not that: most turns answer straight off a primed prefix, and a row
    per turn — opened, settled, and pruned a day later — would bury the handful of rows that
    explain a real spike. So the row is opened by the first publish that carries any PROGRESS
    (see `publish`) and settled on the way out only if it exists.

    `detail` names the work in the words the surfaces will show — the caller is the only one
    who knows them. A prefill's wait is the model eating whatever is NEW in the prompt, which
    on a tool round is the page it just fetched and not the owner's question, and a status
    line that says "your prompt" for that is describing the wrong thing (`llm.router`).
    Defaults to the ambient reason (`because`), like every other row here.

    `ref` names whose wait it is ("chat:<uuid>", "task:<uuid>"), so a chat's status line can
    tell its own prefill from another run's on the same box (`in_flight`).

    Yields `(publish, finish)`. FINISH MATTERS: the work being narrated here can end long
    before the block does. A prefill ends at the turn's first token, while the block wraps the
    whole stream — so a row left to the exit stays open for the entire generation, and
    `in_flight` keeps handing it to the status line. MEASURED on the box 2026-08-21: a turn
    read "Reading your prompt… 4%" while its reasoning was visibly streaming, because the row
    outlived the prefill by the length of the answer.

    Everything here is best-effort in the usual way: a database hiccup costs a narration,
    never the turn."""
    row: uuid.UUID | None = None
    reason = detail if detail is not None else _reason.get()

    async def publish(
        fraction: float, rate: float | None = None, prompt: PromptTokens | None = None
    ) -> None:
        nonlocal row
        if row is None:
            # A ZERO does not open one either. The first sample of a slow turn regularly
            # lands before its first batch is through (measured: three consecutive reads at
            # `processed: 0`), and a turn that then answers off its cached prefix left a row
            # that lived a fifth of a second at 0% — five of them in five minutes on
            # 2026-08-28, each one a flash of "Reading your prompt… 0%" for a wait that never
            # happened. The row wants the first evidence of a wait, not the first reading.
            if fraction <= 0:
                return
            row = uuid.uuid4()
            await _write(
                _INSERT_OPEN,
                {
                    "id": row,
                    "kind": kind,
                    "subject": subject,
                    "detail": _clip(reason),
                    "source": _source,
                    "ref": ref,
                },
            )
        await _write(_PROGRESS, _progress_params(row, fraction, rate, prompt))

    async def finish() -> None:
        """Settle now. Idempotent, so the caller may say so at the moment the work ends and
        the block's exit can still be the backstop for the paths that never get there."""
        nonlocal row
        if row is not None:
            settled, row = row, None
            await _write(_SETTLE, {"id": settled, "status": "ok", "detail": _clip(reason)})

    try:
        yield publish, finish
    finally:
        await finish()


async def progress(fraction: float, rate: float | None = None) -> None:
    """Publish how far the enclosing `span` has got, as 0..1.

    Called once a second from the load watchdog, which is already sampling device memory at
    that cadence for a different reason — so the reading costs a row update and no new probe
    of anything. Outside a span (or before one has opened) it is a no-op, like every other
    write here.

    Clamped to 0..1 rather than validated, because both denominators are estimates: the
    catalog's weight size for the read, and a token estimate for the prefill. One that runs
    ahead reads as arrival; one that runs behind leaves the bar short of full, which is
    honest — we do not know the rest.

    Clamped MONOTONICALLY too, in the SQL above: a fraction never goes down within a span.

    `rate` is the prefill speed in tokens/sec when the work being narrated is a prefill (a
    load's priming warm-up is one); a weights read has none."""
    row = _open_row.get()
    if row is None:
        return
    await _write(_PROGRESS, _progress_params(row, fraction, rate))


def _status(status: str, at: datetime, ended_at: datetime | None, now: datetime) -> str:
    """`stale` for a row left open by a process that died under it — see STALE_AFTER."""
    if ended_at is None and status == "running" and now - at > STALE_AFTER:
        return "stale"
    return status


async def recent(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    *,
    seconds: float,
    now: datetime | None = None,
) -> list[dict[str, object]]:
    """Events OVERLAPPING the trailing window, oldest first — the same ordering as the graph
    they sit under.

    Overlap, not "started inside": a 90-second load is the explanation for the whole last
    minute of trace whether it is still running or settled ten seconds ago. Selecting on
    start alone made a load vanish from the 1m range at the instant it finished — the row
    went from "loading gpt-oss-120b…" to gone rather than to "loaded gpt-oss-120b", while
    the spike it caused was still on screen above it.

    Epoch milliseconds, matching the vitals history, so the surface can place an event
    against the plot without a timezone or precision argument."""
    moment = now or datetime.now(tz=UTC)
    cutoff = moment - timedelta(seconds=seconds)
    async with scoped_session(maker, ctx) as session:
        rows = (
            await session.execute(
                text(
                    """
                    SELECT at, ended_at, kind, subject, detail, status, source, progress
                    FROM app.box_events
                    WHERE at >= :cut OR ended_at >= :cut OR ended_at IS NULL
                    ORDER BY at
                    """
                ),
                {"cut": cutoff},
            )
        ).all()
    out: list[dict[str, object]] = []
    for row in rows:
        status = _status(row.status, row.at, row.ended_at, moment)
        # A stale row is open only because the process that opened it died — it is not
        # overlapping anything, so it earns its place only while its START is still inside
        # the window. Otherwise a dead process's leftovers would sit at the top of the list
        # forever, claiming to be the most recent thing the box did.
        if status == "stale" and row.at < cutoff:
            continue
        out.append(
            {
                "at_ms": int(row.at.timestamp() * 1000),
                "ended_ms": int(row.ended_at.timestamp() * 1000) if row.ended_at else None,
                "kind": row.kind,
                "subject": row.subject,
                "detail": row.detail,
                "status": status,
                "source": row.source,
                # Only while it is still climbing. A settled row's last sample is a
                # fossil — "loaded gpt-oss-120b" with a 94% beside it invites the reading
                # that 6% of it failed to arrive.
                "progress": row.progress if row.ended_at is None else None,
            }
        )
    return out


async def in_flight(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    *,
    kinds: tuple[str, ...] = (MODEL_LOAD, PREFILL),
    now: datetime | None = None,
) -> dict[str, object] | None:
    """The `kind` of work happening RIGHT NOW, or None when nothing is — the narrow read
    behind every surface that says "loading gpt-oss-120b…" in the present tense.

    Separate from `recent` because the question is different. `recent` answers "what
    overlapped the window the graph is showing", which is a list and belongs under a plot;
    this answers "is the box loading something this second", which is one row and belongs
    on a status line. Reading it out of `recent` would mean pulling the whole window and
    filtering in the caller, once per frame per surface.

    Rows older than STALE_AFTER are excluded rather than returned as stale: a status line
    has no way to render "we stopped watching", so the honest degradation is to fall
    silent. The vitals list, which CAN say it, still does (see `recent`).

    Newest-first with a limit of one: only one model loads at a time (the evictor makes
    room before the load starts), but a row left open by a process that died under it can
    still sit inside the staleness window, and the newer row is the true one.

    Answers for a LOAD or a PREFILL by default, and returns `kind` so the caller can word the
    two differently ("loading gpt-oss-120b" against "reading your prompt"). They are the same
    question to a status line — what is the GPU doing this second — and they cannot overlap
    for one model, because the prefill runs on weights the load has already finished.

    `others` are the prefills open beside the newest row. With helpers reading at the same
    time as the chat that sent them, the newest row is often a helper's, and a chat that shows
    only its own prefill would lose its line to it."""
    moment = now or datetime.now(tz=UTC)
    async with scoped_session(maker, ctx) as session:
        rows = (
            await session.execute(
                text(
                    """
                    SELECT at, kind, subject, detail, source, progress, prefill_tps, ref,
                           prompt_tokens, cached_tokens, read_tokens
                    FROM app.box_events
                    WHERE kind = ANY(:kinds)
                      AND ended_at IS NULL
                      AND status = 'running'
                      AND at >= :cut
                    ORDER BY at DESC
                    LIMIT :limit
                    """
                ),
                {"kinds": list(kinds), "cut": moment - STALE_AFTER, "limit": _IN_FLIGHT_MAX},
            )
        ).all()
    if not rows:
        return None
    newest, *rest = (_flying(row) for row in rows)
    return {**newest, "others": [r for r in rest if r["kind"] == PREFILL]}


# More runs than the engine has sessions cannot be reading at once.
_IN_FLIGHT_MAX = 16


def _flying(row: Any) -> dict[str, object]:
    return {
        "at_ms": int(row.at.timestamp() * 1000),
        "kind": row.kind,
        "subject": row.subject,
        "detail": row.detail,
        "source": row.source,
        "progress": row.progress,
        "prefill_tps": row.prefill_tps,
        "ref": row.ref,
        "prompt_tokens": row.prompt_tokens,
        "cached_tokens": row.cached_tokens,
        "read_tokens": row.read_tokens,
    }


async def prune(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    *,
    now: datetime | None = None,
) -> int:
    """Delete rows past RETENTION. Returns the number removed."""
    moment = now or datetime.now(tz=UTC)
    async with scoped_session(maker, ctx) as session:
        result = await session.execute(
            text("DELETE FROM app.box_events WHERE at < :cut"), {"cut": moment - RETENTION}
        )
    return cast("Any", result).rowcount or 0
