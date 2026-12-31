"""Worker entrypoint: the job-queue loop.

Single-threaded by design at personal scale: claim one job, run it, repeat.
Startup backfill enqueues ingestion for every note still marked 'pending'
(migration 0003 stamps all pre-existing notes with it), so the index
self-heals after upgrades without manual intervention. The heartbeat log
line keeps the service honest in `docker compose ps` and the Ops screen.
"""

import asyncio
import contextlib
import inspect
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Protocol, cast

import httpx
import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from jbrain import box_events, external_calls, model_calls, ops_metrics, phone_trail, queue
from jbrain.agent.session import AgentSessionRepo
from jbrain.agent.transcript_store import AgentTranscript
from jbrain.analysis import purge
from jbrain.analysis.consolidation import Consolidator
from jbrain.analysis.converse import NOTE_CONVERSE_SPEC, note_converse_handler
from jbrain.analysis.hygiene import ENTITY_HYGIENE_SPEC, entity_hygiene_handler
from jbrain.analysis.pipeline import AnalysisPipeline
from jbrain.analysis.predicates import retire_open_new_predicate_cards
from jbrain.analysis.rebuild import GRAPH_REBUILD_SPEC, graph_rebuild_handler
from jbrain.analysis.reembed import REEMBED_SPEC, reembed_handler
from jbrain.analysis.tagconsolidate import TAG_CONSOLIDATE_SPEC, tag_consolidate_handler
from jbrain.cards.graded import GradedPrices
from jbrain.cards.job import CARD_SCAN_SPEC, CardScanJob
from jbrain.config import get_settings
from jbrain.db.session import ScopeStampError, SessionContext, narrowed_context
from jbrain.embed import (
    ExternalSourceEmbedder,
    NoteEmbedder,
    PredicateEmbedder,
    ResearchReportEmbedder,
    TeiEmbedClient,
)
from jbrain.external.corpus import EMBED_EXTERNAL_SOURCE_SPEC
from jbrain.external.report_titler import ResearchReportTitler
from jbrain.external.research_corpus import (
    EMBED_RESEARCH_REPORT_SPEC,
    TITLE_RESEARCH_REPORT_SPEC,
)
from jbrain.food import refs as food_refs
from jbrain.food.adjust import FOOD_ADJUST_SPEC, FoodAdjuster
from jbrain.food.analyze import searxng_search
from jbrain.food.estimate import FOOD_ESTIMATE_SPEC, FoodEstimator
from jbrain.food.leftovers import FOOD_LEFTOVERS_SPEC, FoodLeftovers
from jbrain.gmail.provider import GmailClientProvider
from jbrain.gmail.triage import TRIAGE_INBOX_SPEC, triage_inbox_handler
from jbrain.ingest import ocr
from jbrain.ingest.emr.import_handler import EMR_PARSE_SPEC, EmrImportPipeline
from jbrain.ingest.emr.intake_handler import EMR_IMPORT_SPEC, EmrIntakePipeline
from jbrain.ingest.ocr import OcrPipeline
from jbrain.ingest.pipeline import IngestPipeline
from jbrain.ingest.stream_analysis import ANALYZE_STREAM_URL_SPEC, StreamAnalysisPipeline
from jbrain.ingest.transcribe_job import TRANSCRIBE_ATTACHMENT_SPEC, TranscribePipeline
from jbrain.ingest.video import VIDEO_ANALYSIS_SPEC, VideoPipeline
from jbrain.llm import build_router, dictation_hold, gateway_regen, gpu_guard
from jbrain.llm.drain import AdmissionGate
from jbrain.llm.engine import ActiveEngine
from jbrain.llm.engine_effort import EngineEffortCache
from jbrain.llm.ledger import ReservationLedger
from jbrain.llm.local_gateway import LocalGatewayClient
from jbrain.llm.residency import (
    ResidencyCoordinator,
    ResidencyError,
    ResidencyWiring,
    pg_box_lock,
    pg_box_try_lock,
)
from jbrain.llm.slot_roles import SlotCapError
from jbrain.log_capture import LogScope, configure_logging
from jbrain.schema import get_registry
from jbrain.sdr import aprslog
from jbrain.settings_store import SqlSettingsStore
from jbrain.storage import FsBlobStore
from jbrain.theme_backgrounds import NIGHTLY_ACTION as THEME_BACKGROUNDS_ACTION
from jbrain.theme_backgrounds import NIGHTLY_SPEC as THEME_BACKGROUNDS_SPEC
from jbrain.theme_backgrounds import nightly_handler as theme_backgrounds_nightly
from jbrain.toolreview.nightly import REPORT_SPEC as TOOL_REVIEW_REPORT_SPEC
from jbrain.toolreview.nightly import REVIEW_SPEC as TOOL_REVIEW_SPEC
from jbrain.toolreview.nightly import ToolReviewRunner, load_tool_docs, tool_review_handlers
from jbrain.toolreview.repo import ToolReviewRepo
from jbrain.transcribe import STT_MODEL, SttClient
from jbrain.usage import SqlUsageRecorder, TokenScope
from jbrain.vision import RapidOcrClient
from jbrain.web.search import SearxngClient
from jbrain.wiki.actions import WIKI_SPECS, wiki_handlers
from jbrain.wiki.lint import WIKI_LINT_SPEC, wiki_lint_handler
from jbrain.wiki.rewriter import LlmRewriter
from jbrain.workflow import dispatcher, scheduler
from jbrain.workflow.preconditions import RETRY_AFTER, Precondition, model_already_loaded
from jbrain.workflow.registry import ACTION_SPECS, ActionRegistry, build_registry
from jbrain.workflow.runlog import (
    PipelineRunLog,
    finalize_job_step,
    reap_idle_run,
    set_run_progress,
)

log = structlog.get_logger()

POLL_SECONDS = 2.0
HEARTBEAT_SECONDS = 60
# Host-metrics sampling cadence, on its own task: every 5 s, bucketed out by the rollups
# (owner, 2026-12-16: "log faster, and then slowly bucket that out"). Container memory, the
# slow part of a reading, rides every sixth, so it keeps its old 30 s pace. The rollup and
# retention pass is slower and rides the job loop like the scheduler tick.
METRICS_SAMPLE_SECONDS = 5
METRICS_CONTAINERS_EVERY = 6
METRICS_MAINTENANCE_SECONDS = 300

# What Box vitals lists a job's model calls under: the kind of work in the owner's words, and
# why it ran. A kind missing here still lists, under its own name made readable.
_JOB_ABOUT: dict[str, tuple[str, str]] = {
    "ingest_note": ("Note intake", "Reading a new note"),
    "note_converse": ("Note reading", "Reading a note"),
    "ocr_attachment": ("Attachment", "Reading text in an attachment"),
    "transcribe_attachment": ("Attachment", "Transcribing a recording"),
    "analyze_video_attachment": ("Video", "Summarizing a video"),
    "analyze_stream_url": ("Stream", "Watching a stream"),
    "emr_import": ("Medical records", "Importing medical records"),
    "emr_parse": ("Medical records", "Reading medical records"),
    "food_estimate": ("JHealth", "Estimating a meal"),
    "food_leftovers": ("JHealth", "Working out what was left of a meal"),
    "food_adjust": ("JHealth", "Adjusting a meal from your correction"),
    "title_research_report": ("Research report", "Titling a report"),
    "triage_inbox": ("Inbox triage", "Sorting the inbox"),
    "entity_hygiene": ("Entity cleanup", "Tidying entities"),
    "wiki_refresh": ("Wiki", "Refreshing the wiki"),
    "wiki_rebuild": ("Wiki", "Rebuilding the wiki"),
    "wiki_reindex": ("Wiki", "Reindexing the wiki"),
    "wiki_prune": ("Wiki", "Pruning the wiki"),
    "wiki_lint": ("Wiki", "Checking the wiki's health"),
    "review_tool_use": ("Tool-use review", "Reviewing a conversation's tool calls"),
    "write_tool_review_report": ("Tool-use review", "Writing the weekly tool-use report"),
    "refresh_theme_backgrounds": ("Chat backgrounds", "Asking for tonight's pictures"),
}


def about_job(job: queue.Job) -> contextlib.AbstractContextManager[None]:
    """The scope a job's model calls run under; a handler that knows more refines it."""
    readable = job.kind.replace("_", " ").capitalize()
    kind, purpose = _JOB_ABOUT.get(job.kind, (readable, readable))
    # Walled, every one: a system job crosses every domain (it ingests a health note, reads a
    # pathology report, transcribes a finance attachment) and its stamp does not say which,
    # so Box vitals shows a job's numbers and never what its calls write.
    return model_calls.about(
        activity=model_calls.JOBS, kind=kind, ref=f"job:{job.id}", purpose=purpose, walled=True
    )


# A handler runs one job. The six shipped kinds take only the payload (they manage
# their own SYSTEM_CTX internally — system pipelines that legitimately cross every
# domain), which is the type the action registry's dispatch table produces. An
# owner/agent-triggered handler may instead accept the resolved execution
# `SessionContext` as a second argument and run its queries under that *narrowed*
# scope (E1); the worker inspects arity (`_invoke`) and passes the context only when
# the handler asks for it, so the existing handlers are untouched. The return is
# `object`: most handlers return None, but the housekeeping sweeps return a work count
# the worker reads to reap an idle (0-work) fire's run.
Handler = Callable[[dict[str, Any]], Awaitable[object]]

# A handler that opts into the narrowed execution scope by accepting it explicitly.
ScopedHandler = Callable[[dict[str, Any], SessionContext], Awaitable[object]]

# A live-progress sink a long-running handler may opt into (a keyword-only `progress`
# parameter): each call updates its run's `progress_note` for the Ops "Runs" screen.
ProgressFn = Callable[[str], Awaitable[None]]


def resolve_exec_context(job: queue.Job) -> SessionContext:
    """The `SessionContext` a claimed job's handler runs under (E1, no confused
    deputy). An UNSTAMPED job (both stamp halves NULL — every job today and the six
    shipped kinds) runs under the all-domains `SYSTEM_CTX`, exactly as before. A
    STAMPED job narrows to its (principal_id, domain_code) scope. A *partial* stamp
    raises ScopeStampError in `narrowed_context` — fail-closed, never a silent
    widening to system (the caller fails the job)."""
    if not job.is_stamped:
        return queue.SYSTEM_CTX
    return narrowed_context(job.principal_id, job.domain_code)


async def _invoke(
    handler: Callable[..., Awaitable[object]],
    payload: dict[str, Any],
    ctx: SessionContext,
    progress: ProgressFn,
) -> object:
    """Call a handler, injecting only the extras it actually declares, and return its
    result. The execution context is passed positionally to a handler with a second
    positional parameter (the narrowed-scope handlers); a `progress` callback is passed
    by keyword to a handler that declares a `progress` parameter (a long sweep reporting
    its progress). A plain payload-only handler is still called exactly as before. The
    return value is the handler's own — most return None; the housekeeping sweeps return
    a work count the caller uses to reap an idle (0-work) fire's run."""
    params = inspect.signature(handler).parameters
    kwargs: dict[str, Any] = {}
    if "progress" in params:
        kwargs["progress"] = progress
    positional = sum(
        1
        for name, p in params.items()
        if name != "progress"
        and p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    )
    if positional >= 2:
        return await cast("ScopedHandler", handler)(payload, ctx, **kwargs)
    return await cast("Handler", handler)(payload, **kwargs)


async def process_one(
    maker: async_sessionmaker[AsyncSession],
    handlers: dict[str, Handler],
    *,
    registry: ActionRegistry | None = None,
    preconditions: Mapping[str, Precondition] | None = None,
) -> bool:
    """Claim and run a single job; returns False when the queue is idle.

    `registry` + `preconditions` enable the engine's precondition gate: an action that
    declares a `precondition` is checked before it runs, and a job whose precondition
    isn't met is DEFERRED (a fixed retry, no attempt burned) rather than run. Both
    default None — without them (every existing test, and any caller that doesn't wire
    a registry) a job runs exactly as before."""
    job = await queue.claim(maker, queue.SYSTEM_CTX)
    if job is None:
        return False
    handler = handlers.get(job.kind)
    if handler is None:
        # Unknown kinds are config drift, not transient errors — retrying
        # them anyway surfaces the problem in attempts/last_error.
        await queue.fail(maker, queue.SYSTEM_CTX, job.id, f"no handler for kind '{job.kind}'")
        log.error("worker.job_unhandled", job_id=job.id, kind=job.kind)
        return True
    try:
        # Resolve the execution scope BEFORE running the handler: a malformed
        # (partial) stamp must fail the job, never silently widen to SYSTEM_CTX.
        exec_ctx = resolve_exec_context(job)
    except ScopeStampError as exc:
        # Fail-closed: a half-stamped job is config drift / a smuggled escalation
        # attempt — fail it permanently rather than run it under any scope.
        await queue.fail(maker, queue.SYSTEM_CTX, job.id, repr(exc), permanent=True)
        log.error("worker.job_bad_scope_stamp", job_id=job.id, kind=job.kind, error=repr(exc))
        return True
    ran_as = "system" if exec_ctx is queue.SYSTEM_CTX else "scoped"

    async def report_progress(note: str) -> None:
        # Live "processed X of Y" on this job's run, for the Ops "Runs" screen.
        # Best-effort: a progress write must never disturb the job it annotates.
        try:
            await set_run_progress(maker, queue.SYSTEM_CTX, job.id, note)
        except Exception:  # noqa: BLE001 — progress is an annotation, never the job's gate
            log.warning("worker.progress_write_failed", job_id=job.id)

    # The precondition gate (engine feature): if this action declares a precondition
    # and it isn't met, defer the job (fixed retry, no attempt burned) instead of
    # running it — so e.g. inbox triage waits for its local model to be resident rather
    # than forcing a swap. Skipped entirely when no registry/preconditions are wired.
    if await _deferred_on_precondition(maker, job, registry, preconditions, report_progress):
        return True

    # Tally the LLM tokens AND capture the structured-log trace this job emits, so its
    # run-log step shows the real cost + duration + a reviewable "full logs" view —
    # not the 0-token placeholder. logs.events is the tap; toks.total the token sum.
    with TokenScope() as toks, LogScope() as logs, about_job(job):
        try:
            result = await _invoke(handler, job.payload, exec_ctx, report_progress)
        except queue.PermanentJobError as exc:
            # Retrying cannot help (e.g. malformed extraction after the re-ask):
            # fail now instead of burning the retry budget.
            exhausted = await queue.fail(maker, queue.SYSTEM_CTX, job.id, repr(exc), permanent=True)
            log.error("worker.job_failed_permanent", job_id=job.id, kind=job.kind, error=repr(exc))
            await _finalize_run_step(maker, job.id, ok=False, toks=toks, logs=logs)
            await _after_exhaustion(maker, job, exhausted)
        except SlotCapError as exc:
            # The same input lands in the same slot with the same cap on every attempt, so
            # retrying only burns the budget. A box event, because a directly-enqueued job has
            # no run step and its last_error reaches no owner surface. Sizes only, no text.
            # Unlike the deferral arm below, this one runs `_after_exhaustion`: the failure is
            # final, so an attachment job's note gets its body-only analysis fallback now,
            # where a deferred job is still alive and will run again.
            exhausted = await queue.fail(maker, queue.SYSTEM_CTX, job.id, repr(exc), permanent=True)
            log.error("worker.job_failed_slot_cap", job_id=job.id, kind=job.kind, error=repr(exc))
            await box_events.record(
                box_events.JOB_TOO_LONG_FOR_SLOT, job.kind, detail=str(exc), status="failed"
            )
            await _finalize_run_step(maker, job.id, ok=False, toks=toks, logs=logs)
            await _after_exhaustion(maker, job, exhausted)
        except (ResidencyError, gpu_guard.GpuBudgetError) as exc:
            # A reservation took the box mid-run: this job started before the run_loop pause
            # engaged, and its model load was refused. DEFER (no attempt burned) so it simply
            # waits for the hold to clear instead of exhausting its retry budget — the pause
            # then keeps it un-claimed until the reservation lifts. The run step stays open (the
            # job isn't done), like a precondition defer.
            # GpuBudgetError joins it: a device refusal is the same answer as a residency
            # refusal — the box has no room right now — and it fell through to the generic
            # handler below, which FAILS the job and burns a retry attempt. A job that could
            # not get memory should wait for memory, not exhaust its budget against it.
            if isinstance(exc, gpu_guard.GpuBudgetError) and exc.permanent:
                # ...unless the refusal is INFEASIBLE: the request exceeds the pool's whole
                # usable capacity, so no eviction can ever satisfy it and the defer above
                # becomes an infinite one. Fail it the way `PermanentJobError` is failed —
                # retrying cannot help, so do not pretend it might.
                exhausted = await queue.fail(
                    maker, queue.SYSTEM_CTX, job.id, repr(exc), permanent=True
                )
                log.error(
                    "worker.job_failed_never_fits",
                    job_id=job.id,
                    kind=job.kind,
                    error=repr(exc),
                )
                # ON THE OWNER'S SURFACE, because this is where a permanent failure would
                # otherwise vanish: a directly-enqueued job (OCR, a note analysis) has no run
                # step, so `_finalize_run_step` returns early and the only other trace is
                # `app.jobs.last_error`, which nothing projects. They have no terminal.
                await box_events.record(
                    box_events.JOB_REFUSED_NO_ROOM,
                    job.kind,
                    detail=str(exc),
                    status="failed",
                )
                await _finalize_run_step(maker, job.id, ok=False, toks=toks, logs=logs)
                # NOT `_after_exhaustion`. Its content fallbacks exist for work that will never
                # finish — a corrupt PDF, a dead audio file — and they DEGRADE the note to
                # body-only analysis, discarding the attachment's text. A capacity refusal is
                # not that: the declaration that produced it is built from the owner's own
                # window and slot settings, so raising slots in the PWA can make every model
                # "never fit" and, on the very first refusal, silently strip OCR text from
                # every affected note. Leave the note alone; the box event above says why.
            else:
                await queue.defer(maker, queue.SYSTEM_CTX, job.id, RETRY_AFTER, reason=repr(exc))
                log.info(
                    "worker.job_deferred_no_room",
                    job_id=job.id,
                    kind=job.kind,
                    error=repr(exc),
                )
        except Exception as exc:  # noqa: BLE001 - one bad job must not kill the worker
            exhausted = await queue.fail(maker, queue.SYSTEM_CTX, job.id, repr(exc))
            log.warning("worker.job_failed", job_id=job.id, kind=job.kind, error=repr(exc))
            # Only finalize when the job is truly done retrying; a re-queued job's
            # step stays open until its terminal attempt.
            if exhausted:
                await _finalize_run_step(maker, job.id, ok=False, toks=toks, logs=logs)
            await _after_exhaustion(maker, job, exhausted)
        else:
            await queue.complete(maker, queue.SYSTEM_CTX, job.id)
            # ran_as records E1's scope choice (system vs scoped) on the audit line:
            # an owner-system run is visible as such, not a smuggled escalation.
            log.info("worker.job_done", job_id=job.id, kind=job.kind, ran_as=ran_as)
            await _finalize_run_step(maker, job.id, ok=True, toks=toks, logs=logs)
            # A reap-eligible housekeeping sweep that reconciled nothing (count 0)
            # leaves a 0-work run behind; drop it so idle fires don't flood the Ops
            # run log. Only these sweeps return an int count, so `result == 0` never
            # matches an ordinary handler (which returns None).
            if job.kind in scheduler.REAPABLE_IDLE_SWEEPS and result == 0:
                await _reap_idle_run(maker, job.id)
    return True


async def _deferred_on_precondition(
    maker: async_sessionmaker[AsyncSession],
    job: queue.Job,
    registry: ActionRegistry | None,
    preconditions: Mapping[str, Precondition] | None,
    report_progress: ProgressFn,
) -> bool:
    """Evaluate the action's precondition (if any) and defer the job when it isn't met.

    Returns True when the job was deferred (the caller should stop and move on), False
    when it should run — including the common cases of no registry/map wired, an action
    with no precondition, or an unmet name with no registered check. A deferred job is
    rescheduled a fixed `RETRY_AFTER` out without burning an attempt, so it can wait
    indefinitely for the condition; its run step is left open (not finalized), exactly
    like a re-queued retry."""
    if registry is None or not preconditions:
        return False
    spec = registry.spec_for_handler(job.kind)
    if spec is None or spec.precondition is None:
        return False
    check = preconditions.get(spec.precondition)
    if check is None:
        return False
    result = await check()
    if result.met:
        return False
    await report_progress(f"deferred: {result.reason}")
    await queue.defer(maker, queue.SYSTEM_CTX, job.id, RETRY_AFTER, reason=result.reason)
    log.info("worker.job_deferred", job_id=job.id, kind=job.kind, reason=result.reason)
    return True


async def _finalize_run_step(
    maker: async_sessionmaker[AsyncSession],
    job_id: str,
    *,
    ok: bool,
    toks: TokenScope,
    logs: LogScope,
) -> None:
    """Stamp the job's outcome + token cost + captured log trace on its dispatched-run
    step (best-effort): a run-log write must never fail the executor job it annotates."""
    try:
        await finalize_job_step(
            maker,
            queue.SYSTEM_CTX,
            job_id,
            ok=ok,
            cost_tokens=toks.total,
            detail=logs.events,
        )
    except Exception:  # noqa: BLE001 — the run-log is an annotation, never the job's gate
        log.warning("worker.run_step_finalize_failed", job_id=job_id)


async def _reap_idle_run(maker: async_sessionmaker[AsyncSession], job_id: str) -> None:
    """Drop the 0-work run an idle housekeeping sweep opened (best-effort): reaping the
    run-log annotation must never fail the executor job that produced it."""
    try:
        await reap_idle_run(maker, queue.SYSTEM_CTX, job_id)
    except Exception:  # noqa: BLE001 — the run-log is an annotation, never the job's gate
        log.warning("worker.reap_idle_run_failed", job_id=job_id)


async def _after_exhaustion(
    maker: async_sessionmaker[AsyncSession], job: queue.Job, exhausted: bool
) -> None:
    """Kind-specific fallbacks once a job has burned its whole retry budget.

    An exhausted ocr_attachment or transcribe_attachment must not strand its note
    unanalyzed: the ingest gate deferred analysis to attachment work that will now
    never finish, so fall back to body-only analysis (jbrain.ingest.ocr's gate
    spans both backends).
    """
    if not exhausted or job.kind not in ("ocr_attachment", "transcribe_attachment"):
        return
    attachment_id = job.payload.get("attachment_id")
    if attachment_id is not None:
        await ocr.enqueue_analysis_fallback(maker, str(attachment_id))


async def _sample_metrics_safely(
    maker: async_sessionmaker[AsyncSession],
    client: httpx.AsyncClient,
    token: str,
    tracker: ops_metrics.RateTracker,
    *,
    containers: bool = True,
) -> None:
    """Store one host-metrics sample, swallowing any error so a supervisor blip
    (or a transient DB error) never disturbs the job loop — like the scheduler tick.
    The `tracker` (one per worker) turns the supervisor's cumulative byte counters
    into the network/disk throughput rates the sample stores."""
    try:
        await ops_metrics.sample_once(
            maker, queue.SYSTEM_CTX, client, token, tracker=tracker, containers=containers
        )
    except Exception as exc:  # noqa: BLE001 - a missed sample must not kill the worker
        log.warning("worker.metrics_sample_error", error=repr(exc))


# Captured at import, so the sampler keeps its own clock whatever a test does to the loop's.
_sampler_sleep = asyncio.sleep


async def _sample_metrics_forever(
    maker: async_sessionmaker[AsyncSession], client: httpx.AsyncClient, token: str
) -> None:
    """Sample the host every `METRICS_SAMPLE_SECONDS`, on a task of its own.

    It used to ride the job loop, which samples only between jobs: a three-minute tool-use
    review left one reading per job, and the 6h graph drew the busiest stretch of the
    night as thin bars with gaps between them (owner, 2026-12-16)."""
    tracker = ops_metrics.RateTracker()
    n = 0
    while True:
        containers = n % METRICS_CONTAINERS_EVERY == 0
        await _sample_metrics_safely(maker, client, token, tracker, containers=containers)
        n += 1
        await _sampler_sleep(METRICS_SAMPLE_SECONDS)


async def _maintain_metrics_safely(maker: async_sessionmaker[AsyncSession], *, boot: bool) -> None:
    """Refresh the minute and hourly rollups and prune past-retention rows — the host-metrics
    tables, and the box-event narration the vitals surface reads (kept a day). The boot
    pass rolls up all but the oldest hour of raw retention in case the worker was down for a while;
    steady-state passes only refresh the trailing few hours."""
    try:
        window = ops_metrics.BOOT_ROLLUP_WINDOW if boot else ops_metrics.ROLLUP_WINDOW
        await ops_metrics.rollup(maker, queue.SYSTEM_CTX, window=window)
        await ops_metrics.prune(maker, queue.SYSTEM_CTX)
        await box_events.prune(maker, queue.SYSTEM_CTX)
        await model_calls.prune(maker, queue.SYSTEM_CTX)
        await external_calls.prune(maker, queue.SYSTEM_CTX)
        await phone_trail.prune(maker, queue.SYSTEM_CTX)
    except Exception as exc:  # noqa: BLE001 - rollup/prune is best-effort maintenance
        log.warning("worker.metrics_maintain_error", error=repr(exc))


async def _prune_aprs_safely(
    maker: async_sessionmaker[AsyncSession], settings: SqlSettingsStore | None
) -> None:
    """Age out heard APRS packets, keeping the owner's own traffic.

    The callsign is read here rather than inside the prune so the decision is visible in
    the log: with none set NOTHING is exempt, and an owner who later sets one would
    otherwise wonder where their own packets went. Best-effort like every other pass on
    this loop — a table that keeps a fortnight and a day is not worth killing the worker
    over."""
    try:
        call = await settings.owner_callsign(queue.SYSTEM_CTX) if settings else None
        removed = await aprslog.prune(maker, queue.SYSTEM_CTX, owner_call=call)
        if removed:
            log.info("worker.aprs_pruned", removed=removed, kept_callsign=call or "")
    except Exception as exc:  # noqa: BLE001 - retention is best-effort maintenance
        log.warning("worker.aprs_prune_error", error=repr(exc))


async def _sweep_reservations_safely(ledger: ReservationLedger | None) -> None:
    """Collect memory reservations abandoned by a process that died mid-transition.

    A BACKSTOP, never the mechanism: every failure path releases its own charge, so anything
    this collects is a bug report and `ledger.swept_abandoned` says so at warning. Without it a
    charge with no process behind it shrinks the budget permanently and the box slowly refuses
    everything. Rides the maintenance tick because that is where this file already prunes the
    other tables that outlive their subjects, and it is fault-swallowed like the rest — a
    missed sweep must never stop the job loop."""
    if ledger is None:
        return
    try:
        await ledger.sweep()
    except Exception as exc:  # noqa: BLE001 — a missed sweep must not kill the worker
        log.warning("worker.reservation_sweep_error", error=repr(exc))


async def run_loop(
    maker: async_sessionmaker[AsyncSession],
    handlers: dict[str, Handler],
    registry: ActionRegistry | None = None,
    settings: SqlSettingsStore | None = None,
    *,
    preconditions: Mapping[str, Precondition] | None = None,
    supervisor_client: httpx.AsyncClient | None = None,
    supervisor_token: str = "",
    reservations: ReservationLedger | None = None,
) -> None:
    # The run-log writer the dispatcher uses when LIVE: one pipeline run per
    # dispatched event (§8). Built once off the same maker (owner-scoped writes).
    run_log = PipelineRunLog(maker)
    # The host-metrics sampler runs beside the loop, never inside it: a job holds the loop for
    # as long as it runs, and the sampler must not wait for it.
    sampler = (
        asyncio.create_task(_sample_metrics_forever(maker, supervisor_client, supervisor_token))
        if supervisor_client is not None
        else None
    )
    try:
        await _run_jobs(
            maker,
            handlers,
            registry,
            settings,
            preconditions=preconditions,
            supervisor_client=supervisor_client,
            reservations=reservations,
            run_log=run_log,
        )
    finally:
        if sampler is not None:
            sampler.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await sampler


async def _run_jobs(
    maker: async_sessionmaker[AsyncSession],
    handlers: dict[str, Handler],
    registry: ActionRegistry | None,
    settings: SqlSettingsStore | None,
    *,
    preconditions: Mapping[str, Precondition] | None,
    supervisor_client: httpx.AsyncClient | None,
    reservations: ReservationLedger | None,
    run_log: PipelineRunLog,
) -> None:
    backfilled = False
    last_heartbeat = 0.0
    last_tick = 0.0
    last_dispatch = 0.0
    last_maintenance = 0.0
    metrics_booted = False
    while True:
        now = time.monotonic()
        if now - last_heartbeat >= HEARTBEAT_SECONDS:
            log.info("worker.heartbeat")
            last_heartbeat = now
        # Box reservation: while a hold stands, PAUSE the background work that would load a
        # model — the scheduler tick (which enqueues research like daily_news), the dispatcher,
        # and the job claim below. Nothing then contends with the hold for unified memory (the
        # OOM this guards; residency also refuses such a load as a backstop). Heartbeat +
        # host-metrics keep running so the box stays observable; the paused work resumes the
        # moment the hold lifts.
        held = False
        if settings is not None:
            with contextlib.suppress(Exception):
                # Either box reservation — a render OR a jmolt night in flight — pauses the
                # background loop so nothing loads a competing local model into the shared box.
                held = bool(await settings.box_hold_names(queue.SYSTEM_CTX))
            with contextlib.suppress(Exception):
                # A talking GrowBot creature holds it too, so its turns get the GPU to
                # themselves (settings_store GROWBOT_PRIORITY_KEY); it lapses minutes after
                # the creature's last turn, and the paused work then runs.
                held = held or await settings.growbot_awake(queue.SYSTEM_CTX)
            with contextlib.suppress(Exception):
                # So does a talk on the owner's watch (settings_store VOICE_AWAKE_UNTIL_KEY).
                held = held or await settings.voice_awake(queue.SYSTEM_CTX)
        # Run the scheduler tick on its own cadence: claim due schedules and
        # enqueue their bound pipelines (workflow/scheduler.py). Cheap when idle
        # (a single indexed due-query) and rides the same loop as the job claim,
        # so a nightly sweep needs no separate timer process.
        if not held and registry is not None and now - last_tick >= scheduler.TICK_SECONDS:
            await scheduler.run_tick_safely(maker, registry)
            last_tick = now
        # Run the dispatcher tick alongside the scheduler tick: claim undispatched
        # events, diff the engine's would-be enqueue against the hardcoded path, and
        # mark them dispatched (workflow/dispatcher.py). In SHADOW (the prod default)
        # it never enqueues; in LIVE (the Wave-2 cutover, an operator settings flip)
        # it also enqueues + run-logs. Gated by `workflow_dispatch` +
        # `workflow_dispatch_mode` and fault-swallowed exactly like the scheduler
        # tick, so it can never disturb the live job loop.
        if (
            not held
            and registry is not None
            and settings is not None
            and now - last_dispatch >= dispatcher.TICK_SECONDS
        ):
            await dispatcher.run_tick_safely(maker, registry, settings=settings, run_log=run_log)
            last_dispatch = now
        if now - last_maintenance >= METRICS_MAINTENANCE_SECONDS:
            if supervisor_client is not None:
                await _maintain_metrics_safely(maker, boot=not metrics_booted)
                await _sweep_reservations_safely(reservations)
                metrics_booted = True
            # NOT behind the supervisor gate: the heard-packet log is a database
            # concern, and a box whose supervisor client is unset would otherwise never
            # prune it — the table growing without bound while everything looked fine.
            await _prune_aprs_safely(maker, settings)
            last_maintenance = now
        try:
            if not backfilled:
                ingests = await queue.backfill_pending_notes(maker, queue.SYSTEM_CTX)
                embeds = await queue.backfill_unembedded_notes(maker, queue.SYSTEM_CTX)
                # Drain the un-integrated backlog (bounded, oldest-first) so a note
                # whose graph producer never ran — a dropped event, a box restarted
                # mid-pass — self-heals at boot rather than at the next edit.
                analyses = await queue.backfill_pending_integration(maker, queue.SYSTEM_CTX)
                # Notes deleted before the purge cascade shipped left orphaned
                # derived artifacts (incl. resolved review history quoting
                # their text); sweep them once per boot.
                purged = await purge.backfill_deleted_note_artifacts(maker)
                # Normalize predicate drift left by older prompt versions.
                consolidations = await queue.backfill_consolidate(maker, queue.SYSTEM_CTX)
                # Retire the open new_predicate backlog the two-tier cutover
                # orphaned. Genuinely one-shot per database (a persisted
                # app.settings marker): reopen_review returns cards to 'open',
                # so a per-boot re-run would delete owner-reopened cards.
                retired_cards = await retire_open_new_predicate_cards(maker)
                # Seed/refresh the canonical_predicates index from the registry.
                predicate_syncs = await queue.backfill_sync_predicates(maker, queue.SYSTEM_CTX)
                backfilled = True
                log.info(
                    "worker.backfill",
                    ingest_jobs=ingests,
                    embed_jobs=embeds,
                    analyze_jobs=analyses,
                    purged_notes=purged,
                    consolidate_jobs=consolidations,
                    retired_predicate_cards=retired_cards,
                    predicate_sync_jobs=predicate_syncs,
                )
            # Claim + run one job — UNLESS a hold stands (then no job runs, so nothing loads a
            # model that would contend with it; the job waits in the queue).
            if not held and await process_one(
                maker, handlers, registry=registry, preconditions=preconditions
            ):
                continue
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - survive DB blips, like the old heartbeat
            log.warning("worker.loop_error", error=repr(exc))
        await asyncio.sleep(POLL_SECONDS)


# After a hard power cut Postgres replays its WAL before it takes connections, and the
# gateway may not be up yet either. One try at boot met "the database system is starting
# up" (2026-12-14), was swallowed, and left the crashed Qwen4's RESIDENT row charged: the
# warm keeper then refused to reload the model ("62.3 promised") until someone intervened.
#
# It must not give up either. An update starts the worker before it syncs the models and starts
# the engine after, so a download keeps the gateway away for as long as it takes: 13 minutes on
# 2026-12-28, past the five this used to try for, and the engine that came back was refused
# room by its own row from before the update. Past the quick attempts it only slows down.
RECONCILE_ATTEMPTS = 60
RECONCILE_INTERVAL_S = 5.0
RECONCILE_SLOW_INTERVAL_S = 15.0


class _Running(Protocol):
    async def running_states(self) -> dict[str, str] | None: ...


class _Reconciles(Protocol):
    async def reconcile(self, resident: set[str]) -> tuple[list[str], list[str]]: ...


async def reconcile_at_start(
    gateway: _Running,
    ledger: _Reconciles,
    *,
    attempts: int = RECONCILE_ATTEMPTS,
    interval_s: float = RECONCILE_INTERVAL_S,
    slow_interval_s: float = RECONCILE_SLOW_INTERVAL_S,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    """Reconcile the ledger against what is running, once, retrying for as long as either side
    is not up yet. Run beside the job loop, not before it, and canceled with it: a box without
    the local-LLM profile never answers `/running`."""
    attempt = 0
    while True:
        attempt += 1
        try:
            # `running_states`, not `running`: an unreachable gateway reads as an empty set
            # there, and reconciling against that would discharge every live model.
            states = await gateway.running_states()
            if states is None:
                raise ConnectionError("the model gateway did not answer /running")
            # The api may finish a load between this read and the ledger's: a row it just
            # moved to RESIDENT must not be swept, so a model seen by a second read counts
            # too (a failed second read adds nothing, and the first still stands).
            after = await gateway.running_states() or {}
            phantoms, foreign = await ledger.reconcile(set(states) | set(after))
        except Exception as exc:
            if attempt < attempts:
                log.info("worker.reservations_reconcile_retry", attempt=attempt, error=str(exc))
            elif attempt == attempts:
                # Said once: a box with no local engine would log it for good.
                log.warning("worker.reservations_reconcile_waiting", error=str(exc))
            await sleep(interval_s if attempt < attempts else slow_interval_s)
            continue
        if phantoms or foreign:
            log.warning("worker.reservations_reconciled", phantoms=len(phantoms), foreign=foreign)
        return


async def run() -> None:
    # Install the capture-tapped log chain so each job's structured-log trace lands
    # on its run step (the Runs "full logs" view); a no-scope job logs as normal.
    configure_logging()
    settings = get_settings()
    engine = create_async_engine(settings.database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    # The worker loads and evicts models of its own (deferred transcription, ingest,
    # workflow jobs), and those are exactly the loads that look like the box misbehaving
    # from the PWA — nothing on screen asked for them. Narrate them under this process's
    # own name so the vitals surface can say which half of the box did it.
    box_events.configure(maker, source="worker")
    model_calls.configure(maker, source="worker")
    await model_calls.settle_orphans()
    external_calls.configure(maker, source="worker")
    blobs = FsBlobStore(settings.blob_dir)
    # Audio transcription is gated on the speech service being configured: no stt_url
    # leaves audio attachments un-enqueued (no chunks) rather than queuing a
    # transcribe_attachment job no model can serve.
    transcribe_enabled = bool(settings.stt_url)
    pipeline = IngestPipeline(
        maker,
        blobs,
        transcribe_enabled=transcribe_enabled,
        transcribe_max_bytes=settings.stt_max_bytes,
    )
    embedder = NoteEmbedder(maker, TeiEmbedClient(settings.embed_url), settings.embed_model)
    predicate_embedder = PredicateEmbedder(
        maker, TeiEmbedClient(settings.embed_url), settings.embed_model
    )
    external_embedder = ExternalSourceEmbedder(
        maker, TeiEmbedClient(settings.embed_url), settings.embed_model
    )
    research_report_embedder = ResearchReportEmbedder(
        maker, TeiEmbedClient(settings.embed_url), settings.embed_model
    )
    # Live per-task routing/reasoning overrides apply to worker LLM calls too,
    # so the settings screen governs background analysis without a restart.
    worker_settings_store = SqlSettingsStore(maker)
    # The host-metrics sampler reads the supervisor (the only container with the
    # host's /proc + /sys mounted) over the internal network. Gated on a token so
    # an unconfigured dev worker doesn't spin on 401s; the worker shares the api's
    # JBRAIN_SUPERVISOR_* env.
    supervisor_client = (
        httpx.AsyncClient(base_url=settings.supervisor_url, timeout=30.0)
        if settings.supervisor_token
        else None
    )
    # Admin client for the local-model gateway (loaded-state + unload), shared by the
    # residency coordinator below and the triage precondition further down.
    # The gpu_probe makes every load through this gateway pass the DEVICE-memory guard
    # (jbrain.llm.gpu_guard): the worker drives its own model swaps over the same box, so
    # leaving it unguarded would leave the exact hole the api side just closed. Built above
    # rather than at its old spot further down because the guard needs it at load time.
    worker_gpu_probe = gpu_guard.SupervisorGpuMemProbe(
        lambda: supervisor_client, settings.supervisor_token
    )
    # ONE ledger for this process, shared by the gateway that charges and the loop that sweeps.
    # Two instances would each keep their own record of what they charged, and the sweeper would
    # be collecting rows the other one still believes it is holding.
    worker_reservations = ReservationLedger(
        maker, source="worker", device_probe=worker_gpu_probe, shadow=False
    )
    llm_gateway = LocalGatewayClient(
        settings.local_llm_url,
        gpu_probe=worker_gpu_probe,
        # The reservation ledger, IN SHADOW — see main.py. Named "worker" so a phantom row can
        # be traced to the half of the box that left it, and so the two processes' charges are
        # distinguishable in the one table they share.
        reservations=worker_reservations,
        # Same overrides the coordinator below budgets with, so the guard reserves for the
        # window llama-swap will really serve rather than the catalog default.
        windows_loader=lambda: worker_settings_store.llm_local_context_windows(queue.SYSTEM_CTX),
        slots_loader=lambda: worker_settings_store.llm_local_parallel_slots(queue.SYSTEM_CTX),
        # Re-stamp the active engine's config before EVERY load, exactly as the api's client
        # does. This was missing, so a window or slot override saved from the PWA or the debug
        # console reached the served command only if the api happened to load the model
        # first: the edit unloads the model, a background job wants it back, and the worker
        # loaded it from the stale file — observed on the box 2026-10-01 as Flash-Next
        # relaunching at `n_ctx_slot = 262144` after its window was set to 131072. The api
        # does the write (jbrain.llm.gateway_regen says why the worker must not).
        config_regen=lambda: gateway_regen.request_regen(
            settings.internal_api_url, settings.supervisor_token
        ),
        # Lets a finished load drop the page-cache copy of the weights it just read. The
        # worker gained the weights mount for this (deploy/docker-compose.yml) — it swaps
        # models for background jobs, so without it half the box's loads left the copy behind.
        models_dir=settings.local_models_dir,
    )
    # A running background call's token count, from its slot (never characters over four).
    model_calls.configure_slots(llm_gateway.slots_now)
    # The box's sole model evictor: llama-swap runs every model in one `swap: false`
    # group (jbrain.llm.llama_swap_config), so it NEVER evicts on its own — an unadmitted
    # local load co-loads the new model beside the resident one and hard-locks the
    # unified-memory box. A background job that swaps large local models (the deferred
    # analyze_stream_url / analyze_video path: caption on the vision model, then summarize
    # on the reasoning model) hit exactly that. build_router now always admits through a
    # coordinator, so passing ours reuses this gateway for the triage precondition too.
    # No schedule_restore here: a background job has no end-of-turn steady state to drift
    # back to, and the next on-demand load re-admits through ensure_room regardless.
    worker_engine = ActiveEngine(
        lambda: worker_settings_store.llm_local_engine_effective(queue.SYSTEM_CTX)
    )
    worker_admission = AdmissionGate(
        lambda: worker_settings_store.llm_local_admission(queue.SYSTEM_CTX)
    )
    residency = ResidencyCoordinator(
        llm_gateway,
        ResidencyWiring(
            windows_loader=lambda: worker_settings_store.llm_local_context_windows(
                queue.SYSTEM_CTX
            ),
            slots_loader=lambda: worker_settings_store.llm_local_parallel_slots(queue.SYSTEM_CTX),
            models_dir=settings.local_models_dir,
            enabled=settings.local_llm_enabled,
            free_ram_fraction=settings.local_llm_free_ram_fraction,
            # Same live floor override the api reads (Server settings), so a change applies to
            # background jobs' model loads too — the worker is the second place this takes effect.
            fraction_loader=lambda: worker_settings_store.llm_local_free_ram_fraction(
                queue.SYSTEM_CTX
            ),
            # The same keep-resident pins the api reads, so a background job's model load
            # ranks victims the way the operator asked too. A pin the worker did not see is a
            # pin that holds until the nightly sweep runs and quietly does not.
            keep_loaded_loader=lambda: worker_settings_store.llm_local_keep_loaded(
                queue.SYSTEM_CTX
            ),
            # Box reservation: while a hold stands, a background job's model load is refused here
            # too (belt-and-suspenders with the run_loop pause below), so it can never evict the
            # hold's models or co-load past physical RAM.
            hold_loader=lambda: worker_settings_store.load_hold_names(queue.SYSTEM_CTX),
            # The operator's restore switch, read live — the SAME key the api's coordinator and
            # the WarmKeeper read. NOT reachable yet: `_auto_restore()` is consulted only inside
            # `_restore`, and this process never calls `schedule_restore` (see above). Wired
            # anyway because W2 of docs/plans/LOCAL_MODEL_ACCESS_PLAN.md moves the check from
            # `_restore` to `admit`, where this coordinator WILL read it — and because
            # `ResidencyWiring` requires every switch to be named, so the alternative is an
            # explicit None claiming the worker does not care.
            #
            # An earlier commit message here claimed the omission "failed OPEN" and cost the owner
            # RAM. That was wrong: with no restore path, the loader was never read at all.
            auto_restore_loader=lambda: worker_settings_store.llm_local_auto_restore(
                queue.SYSTEM_CTX
            ),
            # Serialize evict+load against the api process (which runs its own coordinator over
            # the same box) so a background job's model swap can't co-load past the free-RAM
            # floor while the api is loading for a chat turn — the cross-process double-load.
            box_lock=pg_box_lock(maker),
            # Restore's lock is the NON-blocking one. It must skip rather than queue: a restore
            # that waits is restoring to a steady state another process is already changing,
            # and while it waits it can hold the per-process load lock against a chat turn.
            box_try_lock=pg_box_try_lock(maker),
            # For the post-load measurement (predicted vs actual device cost). The guard itself
            # lives on the gateway above, where no caller can route around it. The SAME probe
            # instance the gateway and the ledger use, not a third of its own.
            gpu_probe=worker_gpu_probe,
            # No WarmKeeper in this process — the api owns priming — so there is no memo
            # to invalidate. Named rather than omitted: this is the last way the worker's
            # gate differs from the api's, and it should be visible at the wiring.
            on_prefix_lost=None,
            # The SAME ledger instance this process's gateway charges through, so the worker's
            # eviction plans and its admission verdicts come from one arithmetic (L3).
            ledger=worker_reservations,
            # The same active-engine gate as the api's coordinator: a background job never
            # loads the engine that is not running (FLASH_NEXT_ENGINE_PLAN §4d).
            engine_loader=worker_engine.get,
            # The engine switch's drain, written by the api: a background job's local load
            # waits it out, then is deferred (a ResidencyError) without burning an attempt.
            admission_gate=worker_admission.wait_open,
        ),
    )
    router = build_router(
        settings,
        recorder=SqlUsageRecorder(maker),
        overrides_loader=lambda: worker_settings_store.llm_task_overrides(queue.SYSTEM_CTX),
        local_windows_loader=lambda: worker_settings_store.llm_local_context_windows(
            queue.SYSTEM_CTX
        ),
        residency=residency,
        # Same prefill diagnostic as the api's router: a deferred job's local turn stalls on
        # prompt evaluation exactly like a chat turn, and the worker's are the loads nobody is
        # watching a screen for — a slow prefill there is invisible until the job is late.
        slots_probe=llm_gateway.slots,
        # The same engine read and drain gate as this process's coordinator, so a nightly
        # job's `local:gpt-oss-120b` runs on Flash-Next while it serves instead of being
        # refused (FLASH_NEXT_ENGINE_PLAN §4c).
        engine_loader=worker_engine.get,
        # And, for the jobs, the owner's dictation: they start once it is done
        # (jbrain.llm.dictation_hold).
        admission_gate=dictation_hold.gate(
            worker_admission.wait_open,
            dictation_hold.DictationHold(
                lambda: worker_settings_store.dictation_hold(queue.SYSTEM_CTX), jobs=True
            ),
        ),
        # The owner's Flash-Next reasoning levels. The api invalidates its own cache on a
        # write; this process sees one through the TTL.
        engine_efforts_loader=EngineEffortCache(
            lambda: worker_settings_store.llm_engine_efforts(queue.SYSTEM_CTX)
        ).get,
    )
    # The report display-title job (external.report_titler): one LLM one-shot per
    # report, so it takes the router rather than the embed container.
    research_report_titler = ResearchReportTitler(maker, router)
    # The embed client also powers entity-resolution layer 2 (similarity);
    # without it the resolver still runs layers 1/2b/3.
    analyzer = AnalysisPipeline(
        maker,
        router,
        embedder=TeiEmbedClient(settings.embed_url),
        embed_model=settings.embed_model,
        # Reads the value_shape_enforce toggle and the predicate-suggestion
        # picker toggle; both default ON, flip off live via a settings upsert.
        settings=SqlSettingsStore(maker),
    )
    # The archivist's Gmail provider, reading OAuth credentials live from the same
    # settings store the API uses (env fallback). The triage_inbox sweep holds the
    # bound `client` method, so a saved credential change takes effect with no restart;
    # until a refresh token exists the sweep fails with a recoverable "connect Gmail"
    # error and retries (docs/archive/EMAIL_ARCHIVIST_PLAN.md).
    gmail_provider = GmailClientProvider(
        worker_settings_store,
        settings,
        base_url=settings.gmail_api_url,
        token_url=settings.gmail_token_url,
    )
    # Eager-load the schema registry so a missing/malformed defs/ fails the
    # worker LOUDLY at startup — never mid-note, where the SchemaError would
    # otherwise re-bill the extraction call on every retry.
    get_registry()
    impls: dict[str, Handler] = {
        "ingest_note": pipeline.ingest_note,
        "embed_note": embedder.embed_note,
        "embed_external_source": external_embedder.embed_external_source,
        "embed_research_report": research_report_embedder.embed_research_report,
        "title_research_report": research_report_titler.title_research_report,
        # The note conversation (AGENT_INGEST_REWRITE.md): the note's ONLY graph
        # producer since R4 deleted `integrate_note` beside it.
        # Its registry is built PER NOTE and holds six tools, not the chat registry: a
        # graph-write handler is bound to ONE note, so there is no session-agnostic copy
        # of it to filter down to, and building from names keeps "this persona reaches
        # nothing else" a property of what was constructed (D16 is a second lock on it).
        # It shares the `AnalysisPipeline` the EMR importer commits through, not a second
        # one: the graph-write tools commit through its `commit_facts`, so sharing it is
        # what gives them entity-resolution layer 2 (the embedder) and the live
        # value-shape setting.
        "note_converse": note_converse_handler(maker, router, pipeline=analyzer),
        "ocr_attachment": OcrPipeline(
            maker, blobs, router, RapidOcrClient(settings.rapidocr_url)
        ).ocr_attachment,
        # The audio sibling: transcribe an audio attachment with Parakeet. The handler is
        # always wired so the action registry pairs; with no speech service ingest
        # enqueues no transcribe job, so it stays dormant.
        "transcribe_attachment": TranscribePipeline(
            maker,
            blobs,
            SttClient(settings.stt_url, timeout=settings.stt_timeout),
            STT_MODEL,
        ).transcribe_attachment,
        # The video sibling (docs/archive/VIDEO_ANALYSIS_PLAN.md): sample + caption frames via
        # the vision route, transcribe the audio via the same speech-to-text path (degrades
        # to frames-only without it), fuse on a timeline, and summarize.
        # On-demand only (the analyze_video tool kicks it, Wave 3), so it stays dormant
        # until asked; the handler is always wired so the action registry pairs.
        "analyze_video_attachment": VideoPipeline(
            maker,
            blobs,
            router,
            transcribe=(
                SttClient(settings.stt_url, timeout=settings.stt_timeout)
                if transcribe_enabled
                else None
            ),
            transcribe_model=STT_MODEL,
        ).analyze_video_attachment,
        # The URL sibling of analyze_video_attachment, deferred off a chat turn
        # (DEFERRED_TOOL_CALLS_PLAN.md P2): resolve a video URL with yt-dlp, run the shared
        # stream pipeline, stream progress onto the result row for the task_status card,
        # and store the finished analysis. Kicked on demand by a deferred analyze_stream.
        "analyze_stream_url": StreamAnalysisPipeline(
            maker,
            blobs,
            router,
            transcribe=(
                SttClient(settings.stt_url, timeout=settings.stt_timeout)
                if transcribe_enabled
                else None
            ),
            transcribe_model=STT_MODEL,
        ).analyze_stream_url,
        # EMR import (docs/plans/EMR_IMPORT_PLAN.md), a two-stage pipeline the seeded
        # `emr_import`/`emr_parse` triggers drive off note.ingested. Stage 1 decrypts the
        # archive in place and re-ingests (enqueue_ingest re-chunks the decrypted PDFs);
        # stage 2 parses those PDFs into cited facts via the shipped arbiter (no LLM).
        "emr_import": EmrIntakePipeline(
            maker,
            blobs,
            enqueue_ingest=lambda nid: queue.enqueue(
                maker, queue.SYSTEM_CTX, "ingest_note", {"note_id": nid}
            ),
        ).intake,
        "emr_parse": EmrImportPipeline(maker, blobs, analyzer).parse,
        # The food tracker's meal estimate, enqueued by /api/food narrowed to its domain. It
        # checks the downloaded food tables and, a couple of times, the box's own SearXNG.
        "food_estimate": FoodEstimator(
            maker,
            blobs,
            router,
            library=food_refs.Tables(maker),
            web=searxng_search(SearxngClient(settings.searxng_url)),
        ).estimate,
        # What was left of a counted meal, from the photo the owner took after it.
        "food_leftovers": FoodLeftovers(maker, blobs, router).run,
        # A counted meal recounted from the owner's correction in words.
        "food_adjust": FoodAdjuster(maker, blobs, router).run,
        # The card scan (docs/plans/CARD_VALUES_PLAN.md), enqueued by /api/cards narrowed to
        # general: read and price every card in a stack's video or photos.
        "card_scan": CardScanJob(
            maker,
            blobs,
            router,
            graded=GradedPrices(
                lambda: worker_settings_store.card_prices_api_key(queue.SYSTEM_CTX)
            ),
        ).run,
        # Retroactive predicate normalization; trigger is the Phase-5 engine.
        "consolidate_predicates": Consolidator(maker).run,
        # Keep the canonical_predicates index in step with the schema registry.
        "sync_predicates": predicate_embedder.sync_predicates,
        # The deleted-note-artifact purge as a fireable action (Phase-5 Track B):
        # the same boot sweep, now also runnable on a nightly schedule / on demand.
        "purge_deleted_artifacts": scheduler.purge_handler(maker),
        # The two boot self-heal backfills as fireable actions (Phase-5 Wave 2 —
        # the dropped-event safety net). They still run at boot below, AND now on a
        # recurring schedule + on-demand from Ops, so a dropped best-effort event
        # self-heals within minutes rather than at the next restart.
        "reconcile_pending_notes": scheduler.reconcile_pending_notes_handler(maker),
        "reconcile_pending_integration": scheduler.reconcile_pending_integration_handler(maker),
        # The unembedded-notes backfill, likewise promoted off boot-only (Track S):
        # a dropped embed_note enqueue no longer strands a note's chunks unembedded
        # until the next restart — it self-heals within minutes / on demand from Ops.
        "reconcile_unembedded_notes": scheduler.reconcile_unembedded_notes_handler(maker),
        # The geofence reconciler backstop (Phase 7 Wave 3c): the scheduled twin of
        # the inline detection at ingest. Rebuilds the place_geofence mirror from the
        # graph and re-evaluates each subject's latest fix, healing a dropped
        # projector hook or inline transition. In-code only (not the app.actions
        # seed); a migration seeds its schedule + pipeline. Runs as the full owner.
        "geofence_sweep": scheduler.geofence_sweep_handler(maker),
        # The research-report expiry sweep (REPORT_EXPIRY_PLAN.md): hard-delete library reports
        # whose opt-in TTL has passed (e.g. a daily_news briefing after 7 days). In-code only
        # (not the app.actions seed); a migration seeds its nightly schedule + pipeline.
        "expire_research_reports": scheduler.expire_research_reports_handler(maker),
        # Phase-6 hygiene sweeps (docs/archive/HYGIENE_SWEEPS_PLAN.md): core-data
        # maintenance, no LLM,
        # in-code only (a migration seeds the schedules, disabled by default). entity_hygiene
        # deletes provisional orphan entities; reembed_stale re-embeds stale-model entities
        # (local embed container); tag_consolidate folds drift tag spellings to canonical.
        "entity_hygiene": entity_hygiene_handler(maker),
        "reembed_stale": reembed_handler(
            maker, embedder=TeiEmbedClient(settings.embed_url), embedding_model=settings.embed_model
        ),
        "tag_consolidate": tag_consolidate_handler(maker),
        # The corpus entity-graph rebuild (analysis/rebuild.py): re-derive every note's
        # graph while KEEPING the notes — the acceptance/rollback instrument Ops -> Reset
        # could never be, since that drops the schema. In-code only (a migration seeds the
        # manual start trigger + the drain schedule); inert unless a run is open.
        "graph_rebuild": graph_rebuild_handler(maker),
        # The archivist's inbox-triage sweep (docs/archive/EMAIL_ARCHIVIST_PLAN.md): classify
        # untriaged inbox mail into triaged/* priority labels, archiving all but `high`
        # (which stays in the inbox). The Gmail mechanics are direct API calls; only the
        # per-message classification is an LLM call (the `triage.classify` route). In-code
        # only (not in the app.actions seed); a migration seeds the schedule. Dormant until
        # Gmail is connected — the handler fails recoverably and retries until then.
        "triage_inbox": triage_inbox_handler(gmail_provider.client, router, maker),
        # The wiki builder (Phase-6 Wave C2): dirty-bit-driven article build + reindex + prune.
        # In-code only (not in the app.actions seed); a migration seeds the schedules. The live
        # LLM rewriter (C2b) drives router.complete behind the grounding gate + wiki-build budget;
        # CI fakes the router. (The deterministic StubRewriter remains the default for tests.)
        **wiki_handlers(
            maker,
            embed=TeiEmbedClient(settings.embed_url),
            embedding_model=settings.embed_model,
            rewriter=LlmRewriter(router, settings=worker_settings_store, ctx=queue.SYSTEM_CTX),
        ),
        # The wiki health sweep (Phase-6 follow-on, docs/archive/WIKI_LINT_PLAN.md) — deterministic
        # checks (Wave A) + the LLM contradiction/stale-claim verifier (Wave B, metered against the
        # SEPARATE wiki-lint budget, router faked in CI). In-code only, not in the app.actions seed;
        # a migration seeds its schedule (disabled) + manual trigger. Standalone from the four
        # builder actions.
        "wiki_lint": wiki_lint_handler(
            maker,
            embedding_model=settings.embed_model,
            router=router,
            settings=worker_settings_store,
        ),
        # The chat's nightly background pictures (theme_backgrounds.py): the render core lives
        # in the api process, so this only marks the night due for its painter. In-code only;
        # a migration seeds the 02:30 schedule.
        THEME_BACKGROUNDS_ACTION: theme_backgrounds_nightly(
            lambda: worker_settings_store, queue.SYSTEM_CTX
        ),
        # The tool-use review (docs/reference/TOOL_USE_REVIEW.md): a local-model read of every
        # agent conversation for tool-calling mistakes, and the weekly report it writes into a
        # chat. In-code only (not in the app.actions seed); migration 0318 seeds the nightly
        # schedule and the report's manual trigger.
        **tool_review_handlers(
            ToolReviewRunner(
                maker=maker,
                router=router,
                repo=ToolReviewRepo(maker),
                settings_store=worker_settings_store,
                sessions=AgentSessionRepo(maker),
                transcript=AgentTranscript(maker),
                docs=load_tool_docs(),
            )
        ),
    }
    # Build the dispatch table from the action registry (W0.1): an action without
    # a handler — or a handler with no registered action — fails the worker LOUDLY
    # here at boot, like the schema registry above, rather than failing a job at run
    # time (the old "no handler for kind" path). Behavior for known kinds is
    # unchanged: the dispatch table is the same {kind: handler} map as before. The
    # registry adds the purge action and the three reconcilers to the shipped six
    # (all in-code only, not in the app.actions seed — see scheduler.PURGE_ACTION /
    # RECONCILE_*_ACTION).
    registry = build_registry(
        (
            *ACTION_SPECS,
            scheduler.PURGE_ACTION,
            scheduler.RECONCILE_PENDING_NOTES_ACTION,
            scheduler.RECONCILE_PENDING_INTEGRATION_ACTION,
            scheduler.RECONCILE_UNEMBEDDED_NOTES_ACTION,
            scheduler.GEOFENCE_SWEEP_ACTION,
            scheduler.EXPIRE_RESEARCH_REPORTS_ACTION,
            TRANSCRIBE_ATTACHMENT_SPEC,
            VIDEO_ANALYSIS_SPEC,
            ANALYZE_STREAM_URL_SPEC,
            EMBED_EXTERNAL_SOURCE_SPEC,
            EMBED_RESEARCH_REPORT_SPEC,
            TITLE_RESEARCH_REPORT_SPEC,
            ENTITY_HYGIENE_SPEC,
            REEMBED_SPEC,
            TAG_CONSOLIDATE_SPEC,
            TRIAGE_INBOX_SPEC,
            *WIKI_SPECS,
            WIKI_LINT_SPEC,
            EMR_IMPORT_SPEC,
            EMR_PARSE_SPEC,
            FOOD_ESTIMATE_SPEC,
            FOOD_LEFTOVERS_SPEC,
            FOOD_ADJUST_SPEC,
            CARD_SCAN_SPEC,
            GRAPH_REBUILD_SPEC,
            NOTE_CONVERSE_SPEC,
            TOOL_REVIEW_SPEC,
            TOOL_REVIEW_REPORT_SPEC,
            THEME_BACKGROUNDS_SPEC,
        )
    )
    handlers = registry.dispatch_table(impls)
    # Action preconditions (workflow.preconditions): named gates the worker evaluates before running
    # a job. `reasoning_model_loaded` keeps the inbox-triage sweep from forcing a local model swap —
    # it runs only when the model `triage.classify` resolves to is already resident (local hosting
    # off is always met). The route is resolved the same way the triage handler resolves it (the
    # task route + live override, no strength tier), so the gate matches what would actually run.
    # The gateway admin client points at the LLM gateway (not whisper's).
    preconditions: dict[str, Precondition] = {
        "reasoning_model_loaded": model_already_loaded(router, llm_gateway, task="triage.classify"),
    }
    reconcile_task: asyncio.Task[None] | None = None
    try:
        # The shadow dispatcher reads its `workflow_dispatch` gate through the same
        # live settings store the LLM router uses, so the operator can silence it
        # without a redeploy.
        # RECONCILE ONCE, at start. Rows for models that are no longer on the
        # box are charges nobody will ever release; left alone they shrink the budget for good
        # and the box slowly refuses everything. Only SETTLED rows are swept — a PLANNED or
        # STARTING row is what a load in progress looks like, and llama-swap owns the model
        # processes, so this process restarting killed nothing. Retried in the background while
        # the database or the gateway is still coming up (`reconcile_at_start`).
        reconcile_task = asyncio.create_task(reconcile_at_start(llm_gateway, worker_reservations))
        await run_loop(
            maker,
            handlers,
            registry,
            settings=worker_settings_store,
            preconditions=preconditions,
            supervisor_client=supervisor_client,
            supervisor_token=settings.supervisor_token,
            reservations=worker_reservations,
        )
    finally:
        if reconcile_task is not None:
            reconcile_task.cancel()
        if supervisor_client is not None:
            await supervisor_client.aclose()
        # Jobs make most of the outside calls; land the buffered ones before the engine goes.
        await external_calls.close()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(run())
