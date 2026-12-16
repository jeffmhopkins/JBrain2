"""Persisting an engine pipeline run: one `runs` row (`kind='pipeline'`) per
dispatched event + a `run_steps` row per enqueued job.

This is the §8 "diagnosable from the run log alone" fill: when the dispatcher
LIVE-enqueues a pipeline (workflow/dispatcher.py), it records the dispatch here so
the engine path is auditable from `app.runs`, exactly like the agent loop is via
`agent/runlog.py` — the shared `runs`/`run_steps` tables (migration 0037). The
agent writer stamps `kind='agent'`; this writer stamps `kind='pipeline'`, the
discriminator that admits a session-less engine run under the table CHECK.

`ran_as` records E1's scope choice on the audit (docs/archive/WORKFLOW_ENGINE_PLAN.md E1):
an event carrying a triggering principal + domain ran `scoped` (the dispatcher
narrowed to that stamp); a system/unstamped event ran `system`. Each `run_step`
carries the `job_id` it enqueued (a nullable FK, SET NULL on job age-out, N2) so a
run drills straight down to the executor jobs it produced.

Writes flow through `scoped_session` under the owner context (runs are owner-only
RLS), mirroring AgentRunLog — the dispatcher's claim loop already runs under
`SYSTEM_CTX` (the owner/system context), so the run row is owner-visible.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any, cast

from sqlalchemy import CursorResult, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.agent import Run, RunStep


@dataclass(frozen=True)
class EnqueuedStep:
    """One enqueued pipeline step to record as a `run_step`: the action's handler
    `kind` (the run-step name) and the `job_id` the dispatcher enqueued for it."""

    kind: str
    job_id: str


class PipelineRunLog:
    """Writer for engine pipeline runs on the unified `runs`/`run_steps` tables.

    Mirrors `agent/runlog.py`'s AgentRunLog style (owner-scoped sessions, the ORM
    models), but stamps `kind='pipeline'` for a session-less engine run rather than
    `kind='agent'`. One `record` call opens a RUNNING run the moment the pipeline's
    steps are enqueued; the worker calls `finalize_job_step` as each step's job
    finishes, so the run reflects real execution — status, duration, and tokens —
    rather than a 0-token placeholder that was `done` before any work ran."""

    def __init__(self, maker: async_sessionmaker[AsyncSession]):
        self._maker = maker

    async def record(
        self,
        ctx: SessionContext,
        *,
        pipeline: str,
        trigger_id: str | None,
        ran_as: str,
        domain_code: str | None,
        principal_id: str | None,
        steps: list[EnqueuedStep],
    ) -> str:
        """Open a RUNNING pipeline run + a step per enqueued job; return the run id.
        The run is NOT done on write — its bound jobs run later in the worker, which
        finalizes each step (and, once every step's job is terminal, the run itself)
        via `finalize_job_step`. Steps start `ok=True` provisionally (the column is
        non-null); a job that fails flips its step to `ok=False` on finalize."""
        run_id = str(uuid.uuid4())
        async with scoped_session(self._maker, ctx) as session:
            session.add(
                Run(
                    id=uuid.UUID(run_id),
                    kind="pipeline",
                    pipeline=pipeline,
                    trigger_id=uuid.UUID(trigger_id) if trigger_id is not None else None,
                    ran_as=ran_as,
                    domain_code=domain_code,
                    principal_id=uuid.UUID(principal_id) if principal_id is not None else None,
                    status="running",
                    step_count=len(steps),
                )
            )
            for idx, step in enumerate(steps):
                session.add(
                    RunStep(
                        run_id=uuid.UUID(run_id),
                        idx=idx,
                        kind="action",
                        name=step.kind,
                        job_id=uuid.UUID(step.job_id),
                        ok=True,
                    )
                )
        return run_id


async def supersede_running_runs(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    *,
    pipeline: str,
) -> int:
    """End any still-`running` runs of `pipeline` before a new fire opens a fresh one
    — "latest run wins" (E4). Returns the number of runs superseded.

    First cancels each such run's still-QUEUED job — a deferred sweep waiting on its
    precondition (e.g. inbox triage's local model not resident) — so a fresh job can
    take its place rather than the fire coalescing onto the one it just superseded.
    Then marks those runs `superseded` with an `ended_at`.

    A run with an actively-RUNNING step is left ALONE (both statements carry the same
    `NOT EXISTS … j.status = 'running'` guard): that job is mid-flight, so its run
    stays `running` and finalizes normally through `finalize_job_step` — we only reap
    the deferred and the orphaned (zero-step, or coalesced) rows that would otherwise
    never close. Both statements are keyed through `run_steps`, so only THIS pipeline's
    jobs are ever touched, never an unrelated `ingest_note`/`embed_note` job."""
    async with scoped_session(maker, ctx) as session:
        await session.execute(
            text(
                "UPDATE app.jobs j"
                "   SET status = 'canceled', finished_at = now(),"
                "       last_error = 'superseded: a newer run of the same pipeline'"
                "  FROM app.run_steps s"
                "  JOIN app.runs r ON r.id = s.run_id"
                " WHERE s.job_id = j.id AND r.pipeline = :pipeline"
                "   AND r.status = 'running' AND j.status = 'queued'"
                "   AND NOT EXISTS ("
                "       SELECT 1 FROM app.run_steps s2 JOIN app.jobs j2 ON j2.id = s2.job_id"
                "       WHERE s2.run_id = r.id AND j2.status = 'running')"
            ),
            {"pipeline": pipeline},
        )
        result = await session.execute(
            text(
                "UPDATE app.runs r"
                "   SET status = 'superseded', ended_at = now(), progress_note = NULL"
                " WHERE r.pipeline = :pipeline AND r.status = 'running'"
                "   AND NOT EXISTS ("
                "       SELECT 1 FROM app.run_steps s JOIN app.jobs j ON j.id = s.job_id"
                "       WHERE s.run_id = r.id AND j.status = 'running')"
            ),
            {"pipeline": pipeline},
        )
    return cast(CursorResult[Any], result).rowcount or 0


async def reap_idle_run(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    job_id: str,
) -> bool:
    """Delete the run a housekeeping sweep just opened when the sweep reconciled
    nothing — so idle reconcile/geofence fires don't flood the Ops run log (the worker
    calls this only for reap-eligible sweeps whose handler reported zero work). Guarded
    to a LONE-step, 0-token, done run (this job's own), so it can never remove a real
    multi-step pipeline run; the `run_steps` FK cascade drops the step. A no-op when the
    job has no run step. Returns True when a run was reaped. Best-effort like
    `finalize_job_step`: a run-log write must never fail the executor job it annotates."""
    async with scoped_session(maker, ctx) as session:
        row = (
            await session.execute(
                text("SELECT run_id FROM app.run_steps WHERE job_id = :jid"),
                {"jid": job_id},
            )
        ).first()
        if row is None:
            return False  # an ad-hoc enqueue with no dispatched run
        result = await session.execute(
            text(
                "DELETE FROM app.runs r"
                " WHERE r.id = :rid AND r.status = 'done' AND r.cost_tokens = 0"
                "   AND (SELECT count(*) FROM app.run_steps s WHERE s.run_id = r.id) = 1"
            ),
            {"rid": str(row.run_id)},
        )
    return (cast(CursorResult[Any], result).rowcount or 0) > 0


async def set_run_progress(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    job_id: str,
    note: str,
) -> None:
    """Update the live progress note on the RUNNING run that owns this job's step
    ("processed 15 of 30 emails"). The Ops "Runs" screen polls it while the run is in
    flight. A no-op when the job has no run step (an ad-hoc enqueue) or its run is no
    longer running. Best-effort: a progress write must never fail the executor job."""
    async with scoped_session(maker, ctx) as session:
        await session.execute(
            text(
                "UPDATE app.runs r SET progress_note = :note"
                " FROM app.run_steps s"
                " WHERE s.job_id = :jid AND r.id = s.run_id AND r.status = 'running'"
            ),
            {"note": note, "jid": job_id},
        )


async def finalize_job_step(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    job_id: str,
    *,
    ok: bool,
    cost_tokens: int,
    detail: list[dict[str, object]] | None = None,
) -> None:
    """Stamp a job's terminal outcome + token cost (+ its captured log `detail`, the
    "full logs" review trace) onto its run-log step, then close the parent run once
    ALL its steps' jobs are terminal — setting status (error if any step failed, else
    done), `ended_at` (so the run shows a real duration), and the run's total tokens.
    A no-op when the job has no run step (an ad-hoc enqueue).

    The worker calls this AFTER the job's queue transition (so this job already reads
    as terminal), best-effort: a run-log hiccup must never fail the executor job."""
    async with scoped_session(maker, ctx) as session:
        row = (
            await session.execute(
                text(
                    "UPDATE app.run_steps SET ok = :ok, cost_tokens = :tok,"
                    " detail = cast(:detail AS jsonb) WHERE job_id = :jid RETURNING run_id"
                ),
                {
                    "ok": ok,
                    "tok": cost_tokens,
                    "detail": json.dumps(detail) if detail else None,
                    "jid": job_id,
                },
            )
        ).first()
        if row is None:
            return  # this job isn't part of a dispatched pipeline run
        await session.execute(
            text(
                "UPDATE app.runs r SET"
                "   status = CASE WHEN EXISTS (SELECT 1 FROM app.run_steps s"
                "                              WHERE s.run_id = r.id AND NOT s.ok)"
                "                  THEN 'error' ELSE 'done' END,"
                "   ended_at = now(),"
                "   progress_note = NULL,"  # the run is closing; a live note no longer applies
                "   cost_tokens = (SELECT COALESCE(SUM(s.cost_tokens), 0)"
                "                  FROM app.run_steps s WHERE s.run_id = r.id)"
                " WHERE r.id = :rid AND r.status = 'running'"
                "   AND NOT EXISTS (SELECT 1 FROM app.run_steps s"
                "                   JOIN app.jobs j ON j.id = s.job_id"
                "                   WHERE s.run_id = :rid AND j.status IN ('queued', 'running'))"
            ),
            {"rid": str(row.run_id)},
        )


async def enqueue_continuation(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    kind: str,
    payload: dict[str, Any],
) -> str | None:
    """Queue the next job of a self-continuing action and add it as a step of the run its
    running job belongs to, so the run stays open, its progress note keeps updating and its
    outcome covers the whole chain, not the first slice. One transaction, so a crash leaves
    neither an orphan job nor a step with no job. None, queuing nothing, when a job of this
    kind is already queued: two chains (a run-now during a night's run) merge into one.

    The worker runs one job at a time, so the one `running` job of this kind is the caller.
    A job enqueued outside any run (a debug enqueue) continues without a run step."""
    from jbrain import queue

    async with scoped_session(maker, ctx) as session:
        waiting = (
            await session.execute(
                text("SELECT 1 FROM app.jobs WHERE kind = :k AND status = 'queued' LIMIT 1"),
                {"k": kind},
            )
        ).first()
        if waiting is not None:
            return None
        job_id = await queue.enqueue_on(session, kind, payload)
        owner = (
            await session.execute(
                text(
                    "SELECT s.run_id FROM app.run_steps s JOIN app.jobs j ON j.id = s.job_id"
                    " JOIN app.runs r ON r.id = s.run_id"
                    " WHERE j.kind = :k AND j.status = 'running' AND r.status = 'running'"
                    " ORDER BY j.locked_at DESC LIMIT 1"
                ),
                {"k": kind},
            )
        ).first()
        if owner is not None:
            await session.execute(
                text(
                    "INSERT INTO app.run_steps (id, run_id, idx, kind, name, job_id, ok)"
                    " SELECT :id, :rid, coalesce(max(idx), -1) + 1, 'action', :k, :jid, true"
                    " FROM app.run_steps WHERE run_id = :rid"
                ),
                {"id": uuid.uuid4(), "rid": owner.run_id, "k": kind, "jid": uuid.UUID(job_id)},
            )
            await session.execute(
                text("UPDATE app.runs SET step_count = step_count + 1 WHERE id = :rid"),
                {"rid": owner.run_id},
            )
        return job_id
