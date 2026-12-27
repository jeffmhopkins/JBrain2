"""The scheduler tick + emergency-trigger fire against real Postgres
(docs/archive/WORKFLOW_ENGINE_PLAN.md §5 Track B): a due schedule claimed SKIP-LOCKED
enqueues its bound pipeline's action onto app.jobs and advances next_run_at
app-side, and the seeded nightly sweeps (migration 0037) are fireable on demand.

The clock is injected (a frozen `now`) so the advance is deterministic — no real
timer — exactly as the unit test does, but here against the real claim query and
the real app.jobs insert."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain import queue
from jbrain.analysis.hygiene import ENTITY_HYGIENE_SPEC
from jbrain.analysis.rebuild import GRAPH_REBUILD_SPEC
from jbrain.analysis.reembed import REEMBED_SPEC
from jbrain.analysis.tagconsolidate import TAG_CONSOLIDATE_SPEC
from jbrain.db.session import scoped_session
from jbrain.theme_backgrounds import NIGHTLY_SPEC as THEME_BACKGROUNDS_SPEC
from jbrain.theme_backgrounds import NIGHTLY_TRIGGER_ID as THEME_BACKGROUNDS_TRIGGER_ID
from jbrain.toolreview.nightly import REPORT_SPEC as TOOL_REVIEW_REPORT_SPEC
from jbrain.toolreview.nightly import REPORT_TRIGGER_ID, REVIEW_ACTION, REVIEW_TRIGGER_ID
from jbrain.toolreview.nightly import REVIEW_SPEC as TOOL_REVIEW_SPEC
from jbrain.wiki.actions import WIKI_SPECS
from jbrain.wiki.lint import WIKI_LINT_SPEC
from jbrain.workflow.registry import ACTION_SPECS, build_registry
from jbrain.workflow.runlog import enqueue_continuation, finalize_job_step
from jbrain.workflow.scheduler import (
    GEOFENCE_SWEEP_ACTION,
    PURGE_ACTION,
    RECONCILE_PENDING_INTEGRATION_ACTION,
    RECONCILE_PENDING_NOTES_ACTION,
    RECONCILE_UNEMBEDDED_NOTES_ACTION,
    ScheduleResolutionError,
    fire_trigger,
    reconcile_pending_integration_handler,
    reconcile_pending_notes_handler,
    reconcile_unembedded_notes_handler,
    scheduler_tick,
)
from tests.conftest import docker_available
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

NOW = datetime(2026, 6, 15, 2, 0, tzinfo=UTC)


def _registry():  # noqa: ANN202
    return build_registry(
        (
            *ACTION_SPECS,
            PURGE_ACTION,
            RECONCILE_PENDING_NOTES_ACTION,
            RECONCILE_PENDING_INTEGRATION_ACTION,
            RECONCILE_UNEMBEDDED_NOTES_ACTION,
            GEOFENCE_SWEEP_ACTION,
            ENTITY_HYGIENE_SPEC,
            REEMBED_SPEC,
            TAG_CONSOLIDATE_SPEC,
            *WIKI_SPECS,
            WIKI_LINT_SPEC,
            GRAPH_REBUILD_SPEC,
            TOOL_REVIEW_SPEC,
            TOOL_REVIEW_REPORT_SPEC,
            THEME_BACKGROUNDS_SPEC,
        )
    )


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _seed_schedule(
    maker: async_sessionmaker,
    *,
    action: str,
    next_run_at: datetime,
    enabled: bool = True,
    manual: bool = True,
) -> dict[str, str]:
    """A schedule + its bound schedule-trigger + a one-action pipeline. Fresh ids
    per call so tests never collide on the seeded nightly rows."""
    ids = {k: str(uuid.uuid4()) for k in ("schedule", "trigger")}
    pipeline = f"test_pipeline_{ids['schedule'][:8]}"
    ids["pipeline"] = pipeline
    steps = f'[{{"action": "{action}", "action_version": 1, "params": {{}}}}]'
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        await s.execute(
            text(
                "INSERT INTO app.pipelines (name, version, steps)"
                " VALUES (:n, 1, cast(:st AS jsonb))"
            ),
            {"n": pipeline, "st": steps},
        )
        await s.execute(
            text(
                "INSERT INTO app.schedules (id, interval_seconds, next_run_at, enabled)"
                " VALUES (:id, 86400, :nr, :en)"
            ),
            {"id": ids["schedule"], "nr": next_run_at, "en": enabled},
        )
        await s.execute(
            text(
                "INSERT INTO app.triggers (id, on_schedule_id, pipeline, manual)"
                " VALUES (:id, :sid, :p, :m)"
            ),
            {"id": ids["trigger"], "sid": ids["schedule"], "p": pipeline, "m": manual},
        )
    return ids


async def _seed_spec_schedule(
    maker: async_sessionmaker,
    *,
    action: str,
    schedule_kind: str,
    next_run_at: datetime | None,
    schedule_freq: str | None = None,
    schedule_days: list[int] | None = None,
    schedule_time: str | None = None,
    run_at: datetime | None = None,
    timezone: str = "UTC",
) -> dict[str, str]:
    """A schedule carrying the task-style spec (migration 0099) + its bound trigger +
    a one-action pipeline. Mirrors _seed_schedule but exercises the non-interval
    kinds the owner's editor writes."""
    ids = {k: str(uuid.uuid4()) for k in ("schedule", "trigger")}
    pipeline = f"test_spec_pipeline_{ids['schedule'][:8]}"
    ids["pipeline"] = pipeline
    steps = f'[{{"action": "{action}", "action_version": 1, "params": {{}}}}]'
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        await s.execute(
            text(
                "INSERT INTO app.pipelines (name, version, steps)"
                " VALUES (:n, 1, cast(:st AS jsonb))"
            ),
            {"n": pipeline, "st": steps},
        )
        await s.execute(
            text(
                "INSERT INTO app.schedules (id, schedule_kind, schedule_freq,"
                " schedule_days, schedule_time, run_at, timezone, next_run_at)"
                " VALUES (:id, :kind, :freq, :days, :time, :run_at, :tz, :nr)"
            ),
            {
                "id": ids["schedule"],
                "kind": schedule_kind,
                "freq": schedule_freq,
                "days": schedule_days or [],
                "time": schedule_time,
                "run_at": run_at,
                "tz": timezone,
                "nr": next_run_at,
            },
        )
        await s.execute(
            text(
                "INSERT INTO app.triggers (id, on_schedule_id, pipeline, manual)"
                " VALUES (:id, :sid, :p, true)"
            ),
            {"id": ids["trigger"], "sid": ids["schedule"], "p": pipeline},
        )
    return ids


async def _jobs_of_kind(maker: async_sessionmaker, kind: str) -> int:
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        return (
            await s.execute(text("SELECT count(*) FROM app.jobs WHERE kind = :k"), {"k": kind})
        ).scalar_one()


async def _total_jobs(maker: async_sessionmaker) -> int:
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        return (await s.execute(text("SELECT count(*) FROM app.jobs"))).scalar_one()


async def _jobs_for_note(maker: async_sessionmaker, kind: str, note_id: str) -> int:
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        return (
            await s.execute(
                text(
                    "SELECT count(*) FROM app.jobs WHERE kind = :k AND payload ->> 'note_id' = :n"
                ),
                {"k": kind, "n": note_id},
            )
        ).scalar_one()


async def _seed_note(
    maker: async_sessionmaker, *, ingest_state: str, integration_state: str
) -> str:
    """A bare note in a given state, with NO ingest/integrate job and NO event —
    exactly the residue a dropped best-effort enqueue would leave behind. The
    reconciler must self-heal it off the state columns alone."""
    nid = str(uuid.uuid4())
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        await s.execute(
            text(
                "INSERT INTO app.notes (id, client_id, domain_code, body,"
                " ingest_state, integration_state)"
                " VALUES (:i, :c, 'general', 'body', :ing, :int)"
            ),
            {"i": nid, "c": nid[:12], "ing": ingest_state, "int": integration_state},
        )
    return nid


async def _seed_unembedded_note(maker: async_sessionmaker) -> str:
    """A note with one NULL-embedding chunk and NO embed_note job — the residue a
    dropped embed enqueue (or a model-wipe) leaves. The unembedded reconciler must
    self-heal it off the chunk state alone."""
    nid = str(uuid.uuid4())
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        await s.execute(
            text(
                "INSERT INTO app.notes (id, client_id, domain_code, body,"
                " ingest_state, integration_state)"
                " VALUES (:i, :c, 'general', 'body', 'indexed', 'integrated')"
            ),
            {"i": nid, "c": nid[:12]},
        )
        await s.execute(
            text(
                "INSERT INTO app.chunks"
                " (id, note_id, domain_code, granularity, seq, text, embedding)"
                " VALUES (gen_random_uuid(), :nid, 'general', 'paragraph', 0, 'c',"
                "         cast(NULL AS vector))"
            ),
            {"nid": nid},
        )
    return nid


async def test_due_schedule_enqueues_its_action_and_advances_next_run_at(
    maker: async_sessionmaker,
) -> None:
    # next_run_at one minute in the past relative to the injected NOW -> due.
    ids = await _seed_schedule(
        maker, action="sync_predicates", next_run_at=NOW - timedelta(minutes=1)
    )

    before = await _jobs_of_kind(maker, "sync_predicates")
    fired = await scheduler_tick(maker, _registry(), now=NOW)

    assert [f.pipeline for f in fired] == [ids["pipeline"]]
    assert len(fired[0].job_ids) == 1
    # The bound action was enqueued onto the real queue (kind = handler key).
    assert await _jobs_of_kind(maker, "sync_predicates") == before + 1

    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        row = (
            await s.execute(
                text("SELECT next_run_at, last_run_at FROM app.schedules WHERE id = :id"),
                {"id": ids["schedule"]},
            )
        ).first()
    # Advanced app-side off the INJECTED clock: last_run = NOW, next = NOW + 1 day.
    assert row is not None
    assert row.last_run_at == NOW
    assert row.next_run_at == NOW + timedelta(days=1)


async def test_due_repeat_schedule_advances_to_next_wall_clock_time(
    maker: async_sessionmaker,
) -> None:
    # A task-style daily repeat at 02:00 UTC, due now (NOW is exactly 02:00): the tick
    # fires it and advances next_run_at to the NEXT day's 02:00 via the task schedule
    # logic — NOT a fixed interval step — proving spec schedules ride the same tick.
    ids = await _seed_spec_schedule(
        maker,
        action="sync_predicates",
        schedule_kind="repeat",
        schedule_freq="daily",
        schedule_time="02:00",
        next_run_at=NOW - timedelta(minutes=1),
    )
    before = await _jobs_of_kind(maker, "sync_predicates")
    fired = await scheduler_tick(maker, _registry(), now=NOW)
    assert [f.pipeline for f in fired] == [ids["pipeline"]]
    assert await _jobs_of_kind(maker, "sync_predicates") == before + 1

    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        row = (
            await s.execute(
                text("SELECT next_run_at, last_run_at FROM app.schedules WHERE id = :id"),
                {"id": ids["schedule"]},
            )
        ).first()
    assert row is not None
    assert row.last_run_at == NOW
    assert row.next_run_at == NOW + timedelta(days=1)


async def test_due_once_schedule_fires_then_clears_next_run_at(
    maker: async_sessionmaker,
) -> None:
    # A one-off due now fires and then has no next fire: next_run_at goes NULL, so it
    # leaves the due set (a spent one-off never re-fires).
    ids = await _seed_spec_schedule(
        maker,
        action="consolidate_predicates",
        schedule_kind="once",
        run_at=NOW - timedelta(minutes=1),
        next_run_at=NOW - timedelta(minutes=1),
    )
    before = await _jobs_of_kind(maker, "consolidate_predicates")
    fired = await scheduler_tick(maker, _registry(), now=NOW)
    assert [f.pipeline for f in fired] == [ids["pipeline"]]
    assert await _jobs_of_kind(maker, "consolidate_predicates") == before + 1

    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        next_run = (
            await s.execute(
                text("SELECT next_run_at FROM app.schedules WHERE id = :id"),
                {"id": ids["schedule"]},
            )
        ).scalar()
    assert next_run is None


async def test_tick_skips_a_not_yet_due_schedule(maker: async_sessionmaker) -> None:
    ids = await _seed_schedule(
        maker, action="consolidate_predicates", next_run_at=NOW + timedelta(hours=1)
    )
    before = await _jobs_of_kind(maker, "consolidate_predicates")
    fired = await scheduler_tick(maker, _registry(), now=NOW)
    assert all(f.trigger_id != ids["trigger"] for f in fired)
    assert await _jobs_of_kind(maker, "consolidate_predicates") == before


async def test_tick_skips_a_disabled_schedule(maker: async_sessionmaker) -> None:
    await _seed_schedule(
        maker,
        action="purge_deleted_artifacts",
        next_run_at=NOW - timedelta(hours=1),
        enabled=False,
    )
    before = await _jobs_of_kind(maker, "purge_deleted_artifacts")
    await scheduler_tick(maker, _registry(), now=NOW)
    assert await _jobs_of_kind(maker, "purge_deleted_artifacts") == before


async def test_fire_trigger_enqueues_immediately(maker: async_sessionmaker) -> None:
    # next_run_at in the future: fire_trigger ignores schedule timing entirely
    # (the emergency Ops path runs a sweep now regardless of cadence).
    ids = await _seed_schedule(
        maker, action="consolidate_predicates", next_run_at=NOW + timedelta(days=1)
    )
    before = await _jobs_of_kind(maker, "consolidate_predicates")
    fired = await fire_trigger(maker, _registry(), ids["trigger"])
    assert fired.pipeline == ids["pipeline"]
    assert await _jobs_of_kind(maker, "consolidate_predicates") == before + 1


async def _queued_of_kind(maker: async_sessionmaker, kind: str) -> int:
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        return (
            await s.execute(
                text("SELECT count(*) FROM app.jobs WHERE kind = :k AND status = 'queued'"),
                {"k": kind},
            )
        ).scalar_one()


async def _run_statuses(maker: async_sessionmaker, pipeline: str) -> list[str]:
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        return list(
            (
                await s.execute(
                    text("SELECT status FROM app.runs WHERE pipeline = :p"), {"p": pipeline}
                )
            ).scalars()
        )


async def _quiesce_kind(maker: async_sessionmaker, kind: str) -> None:
    """Cancel any leftover active jobs of `kind` from a prior test. The coalesce guard
    (queue.has_active_kind) is keyed by kind, not by pipeline, so a preconditioned
    sweep's job left queued by an earlier test would suppress this test's first fire.
    The shared-container suite has no per-test rollback, so reset the kind explicitly."""
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        await s.execute(
            text(
                "UPDATE app.jobs SET status = 'canceled', finished_at = now()"
                " WHERE kind = :k AND status IN ('queued', 'running')"
            ),
            {"k": kind},
        )


async def test_refire_supersedes_prior_deferred_run_and_replaces_its_job(
    maker: async_sessionmaker,
) -> None:
    # A preconditioned action can sit DEFERRED (queued, waiting on its model to load)
    # with an open run row. Re-firing its schedule must NOT stack a second orphan: it
    # supersedes the prior run, CANCELS its deferred job, and enqueues a fresh one in
    # its place ("latest run wins"). So there is always exactly one live run + one
    # active job, never a growing trail of `running` rows.
    from jbrain.gmail.triage import TRIAGE_INBOX_SPEC

    registry = build_registry((*ACTION_SPECS, TRIAGE_INBOX_SPEC))
    await _quiesce_kind(maker, "triage_inbox")
    ids = await _seed_schedule(maker, action="triage_inbox", next_run_at=NOW)

    first = await fire_trigger(maker, registry, ids["trigger"])
    assert len(first.job_ids) == 1
    first_job = first.job_ids[0]

    second = await fire_trigger(maker, registry, ids["trigger"])
    assert len(second.job_ids) == 1
    assert second.job_ids[0] != first_job  # a fresh job, not the coalesced original

    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        first_status = (
            await s.execute(text("SELECT status FROM app.jobs WHERE id = :j"), {"j": first_job})
        ).scalar_one()
    assert first_status == "canceled"  # the deferred job was dropped
    assert sorted(await _run_statuses(maker, ids["pipeline"])) == ["running", "superseded"]
    assert await _queued_of_kind(maker, "triage_inbox") == 1  # exactly one active job


async def test_refire_does_not_interrupt_a_running_job(maker: async_sessionmaker) -> None:
    # If the prior job is actively RUNNING (mid-execution), a re-fire must NOT cancel
    # it or supersede its run — only deferred/orphaned runs are reaped. The re-fire
    # coalesces (enqueues nothing) and opens no new run, so the in-flight job finalizes
    # normally rather than being abandoned mid-sweep.
    from jbrain.gmail.triage import TRIAGE_INBOX_SPEC

    registry = build_registry((*ACTION_SPECS, TRIAGE_INBOX_SPEC))
    await _quiesce_kind(maker, "triage_inbox")
    ids = await _seed_schedule(maker, action="triage_inbox", next_run_at=NOW)

    first = await fire_trigger(maker, registry, ids["trigger"])
    running_job = first.job_ids[0]
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        await s.execute(
            text("UPDATE app.jobs SET status = 'running', locked_at = now() WHERE id = :j"),
            {"j": running_job},
        )

    second = await fire_trigger(maker, registry, ids["trigger"])
    assert second.job_ids == []  # coalesced onto the in-flight job

    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        job_status = (
            await s.execute(text("SELECT status FROM app.jobs WHERE id = :j"), {"j": running_job})
        ).scalar_one()
    assert job_status == "running"  # untouched
    assert await _run_statuses(maker, ids["pipeline"]) == ["running"]  # no new orphan opened


async def test_refire_leaves_other_pipelines_runs_untouched(maker: async_sessionmaker) -> None:
    # Reaping is scoped to the FIRING pipeline: another pipeline's running run is left
    # alone. Guards against a global "cancel every running run" that would clobber an
    # unrelated in-flight sweep.
    from jbrain.gmail.triage import TRIAGE_INBOX_SPEC

    registry = build_registry((*ACTION_SPECS, TRIAGE_INBOX_SPEC))
    await _quiesce_kind(maker, "triage_inbox")
    a = await _seed_schedule(maker, action="triage_inbox", next_run_at=NOW)
    b = await _seed_schedule(maker, action="consolidate_predicates", next_run_at=NOW)

    await fire_trigger(maker, registry, b["trigger"])  # B opens a running run
    await fire_trigger(maker, registry, a["trigger"])  # first triage run
    await fire_trigger(maker, registry, a["trigger"])  # re-fire A -> reaps A only

    assert await _run_statuses(maker, b["pipeline"]) == ["running"]  # B untouched


async def test_fire_trigger_records_a_running_run_on_the_run_log(
    maker: async_sessionmaker,
) -> None:
    # A fired trigger opens a RUNNING runs row (kind='pipeline') + a run_step per
    # enqueued job, so a manual "Run now" / nightly sweep is auditable from the Ops
    # Runs surface — not just a silent job on the queue (the gap this closes). The
    # run stays running (no ended_at) until the worker finalizes its job's step.
    ids = await _seed_schedule(
        maker, action="consolidate_predicates", next_run_at=NOW + timedelta(days=1)
    )
    fired = await fire_trigger(maker, _registry(), ids["trigger"])
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        run = (
            await s.execute(
                text(
                    "SELECT id, kind, trigger_id, ran_as, status, step_count, ended_at"
                    " FROM app.runs WHERE pipeline = :p"
                ),
                {"p": ids["pipeline"]},
            )
        ).first()
        assert run is not None
        assert run.kind == "pipeline"
        assert str(run.trigger_id) == ids["trigger"]
        assert run.ran_as == "system"
        assert run.status == "running"  # not finalized until the job runs
        assert run.ended_at is None
        assert run.step_count == 1
        steps = (
            await s.execute(
                text("SELECT name, job_id FROM app.run_steps WHERE run_id = :r ORDER BY idx"),
                {"r": str(run.id)},
            )
        ).all()
    assert [st.name for st in steps] == ["consolidate_predicates"]
    assert {str(st.job_id) for st in steps} == set(fired.job_ids)


async def test_finalize_job_step_closes_the_run_with_tokens_and_duration(
    maker: async_sessionmaker,
) -> None:
    # When the worker finishes a dispatched job, finalize_job_step stamps the step's
    # outcome + token cost and, once every step's job is terminal, closes the run:
    # status done, ended_at set (a real duration), cost_tokens = sum of its steps.
    ids = await _seed_schedule(
        maker, action="consolidate_predicates", next_run_at=NOW + timedelta(days=1)
    )
    fired = await fire_trigger(maker, _registry(), ids["trigger"])
    job_id = fired.job_ids[0]
    # Simulate the worker reaching the job's terminal queue state before finalizing.
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        await s.execute(
            text("UPDATE app.jobs SET status = 'done', finished_at = now() WHERE id = :j"),
            {"j": job_id},
        )
    trace = [{"event": "llm.complete", "task": "x", "tokens": 1234}]
    await finalize_job_step(
        maker, queue.SYSTEM_CTX, job_id, ok=True, cost_tokens=1234, detail=trace
    )
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        run = (
            await s.execute(
                text("SELECT status, ended_at, cost_tokens FROM app.runs WHERE pipeline = :p"),
                {"p": ids["pipeline"]},
            )
        ).first()
        step = (
            await s.execute(
                text("SELECT ok, cost_tokens, detail FROM app.run_steps WHERE job_id = :j"),
                {"j": job_id},
            )
        ).first()
    assert run is not None and run.status == "done"
    assert run.ended_at is not None  # a real duration is now computable
    assert run.cost_tokens == 1234
    assert step is not None and step.ok is True and step.cost_tokens == 1234
    assert step.detail == trace  # the captured "full logs" trace round-trips


async def test_finalize_job_step_marks_a_failed_run_error(maker: async_sessionmaker) -> None:
    # A failed job flips its step to ok=False and the run to status='error'.
    ids = await _seed_schedule(
        maker, action="consolidate_predicates", next_run_at=NOW + timedelta(days=1)
    )
    fired = await fire_trigger(maker, _registry(), ids["trigger"])
    job_id = fired.job_ids[0]
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        await s.execute(
            text("UPDATE app.jobs SET status = 'failed', finished_at = now() WHERE id = :j"),
            {"j": job_id},
        )
    await finalize_job_step(maker, queue.SYSTEM_CTX, job_id, ok=False, cost_tokens=42)
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        status = (
            await s.execute(
                text("SELECT status FROM app.runs WHERE pipeline = :p"), {"p": ids["pipeline"]}
            )
        ).scalar_one()
    assert status == "error"


async def test_fire_trigger_require_manual_rejects_a_non_manual_trigger(
    maker: async_sessionmaker,
) -> None:
    # The Ops emergency endpoint passes require_manual=True; a schedule-bound but
    # non-manual trigger must NOT be hand-fireable (the scheduler tick still fires it).
    ids = await _seed_schedule(
        maker,
        action="consolidate_predicates",
        next_run_at=NOW + timedelta(days=1),
        manual=False,
    )
    with pytest.raises(ScheduleResolutionError):
        await fire_trigger(maker, _registry(), ids["trigger"], require_manual=True)
    # ...but the tick path (no require_manual) fires it fine.
    fired = await fire_trigger(maker, _registry(), ids["trigger"])
    assert fired.pipeline == ids["pipeline"]


async def test_seeded_nightly_sweeps_exist_and_are_fireable(maker: async_sessionmaker) -> None:
    """The seed migrations register the nightly sweeps as manual, schedule-bound
    triggers; EVERY one is fireable on demand (the emergency Ops control), and each
    resolves against the worker-equivalent registry — the drift guard for the api/worker
    action-registry lockstep."""
    # The self-improvement/eval nightlies (eval_run + the Loop 2-4 actions) were
    # removed from the action registry; their seed rows are torn down in a later
    # migration wave, so exclude them here to stay in lockstep with the registry.
    removed_pipelines = (
        "nightly_eval_run",
        "nightly_skill_distill",
        "nightly_skill_sweep",
        "nightly_predicate_review",
        "nightly_correction_mine",
        "nightly_prompt_self_edit",
    )
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        rows = [
            r
            for r in (
                await s.execute(
                    text(
                        "SELECT t.id, t.pipeline FROM app.triggers t"
                        " JOIN app.schedules s ON s.id = t.on_schedule_id"
                        " WHERE t.manual AND t.pipeline LIKE 'nightly_%'"
                    )
                )
            ).all()
            if r.pipeline not in removed_pipelines
        ]
    pipelines = {r.pipeline for r in rows}
    assert pipelines == {
        "nightly_consolidate_predicates",
        "nightly_sync_predicates",
        "nightly_purge_deleted_artifacts",
        "nightly_wiki_refresh",
        "nightly_wiki_prune",
        "nightly_wiki_lint",
        "nightly_entity_hygiene",
        "nightly_reembed_stale",
        "nightly_tag_consolidate",
        "nightly_tool_review",  # 0318
        "nightly_theme_backgrounds",  # 0400
    }
    # EVERY seeded nightly trigger resolves + enqueues against the worker-equivalent
    # registry Ops fires against — the lockstep guard that no in-code action is left out
    # of the api/worker registry composition (else POST /ops/triggers/{id}/run would raise
    # ActionRegistryError on registry.get). Firing a manual trigger works even while its
    # schedule is disabled (the whole point of the emergency control).
    registry = _registry()
    before = await _total_jobs(maker)
    for r in rows:
        await fire_trigger(maker, registry, str(r.id))
    assert await _total_jobs(maker) == before + len(rows)


async def test_nightly_wiki_schedules_are_enabled(maker: async_sessionmaker) -> None:
    """Migration 0121 flips the three nightly wiki schedules ON — the builder's refresh (03:30) +
    prune (03:45) and the health sweep lint (04:00). `wiki_rebuild`/`wiki_reindex` stay Ops-manual
    (disabled schedule) — a full re-derive / index re-embed is on-demand, not nightly."""
    enabled_ids = {
        "00000000-0000-0000-0000-0000000f0001",  # nightly_wiki_refresh
        "00000000-0000-0000-0000-0000000f0003",  # nightly_wiki_prune
        "00000000-0000-0000-0000-0000000c0021",  # nightly_wiki_lint
    }
    manual_only = {
        "00000000-0000-0000-0000-0000000f0005",  # wiki_rebuild_all
        "00000000-0000-0000-0000-0000000f0007",  # wiki_reindex_all
    }
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        rows = (
            await s.execute(
                text("SELECT id, enabled FROM app.schedules WHERE id = ANY(:ids)"),
                {"ids": list(enabled_ids | manual_only)},
            )
        ).all()
    state = {str(r.id): r.enabled for r in rows}
    for sid in enabled_ids:
        assert state.get(sid) is True, f"{sid} must be enabled by 0121"
    for sid in manual_only:
        assert state.get(sid) is False, f"{sid} must stay Ops-manual (disabled)"


# --- the dropped-event safety net (Wave 2 — the whole point of this task) -----


async def test_seeded_reconciler_sweeps_exist_and_are_fireable(maker: async_sessionmaker) -> None:
    """Migrations 0041/0042 seed the three reconcilers as recurring (300s), manual,
    schedule-bound triggers; each is fireable on demand from Ops."""
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        rows = (
            await s.execute(
                text(
                    "SELECT t.id, t.pipeline, s.interval_seconds FROM app.triggers t"
                    " JOIN app.schedules s ON s.id = t.on_schedule_id"
                    " WHERE t.manual AND t.pipeline LIKE 'reconcile_%'"
                )
            )
        ).all()
    by_pipeline = {r.pipeline: r for r in rows}
    assert set(by_pipeline) == {
        "reconcile_pending_notes",
        "reconcile_pending_integration",
        "reconcile_unembedded_notes",
    }
    # Recurring, not nightly: 5-minute cadence bounds dropped-event staleness.
    assert all(r.interval_seconds == 300 for r in rows)
    # Fire one on demand and confirm the reconcile job lands.
    before = await _jobs_of_kind(maker, "reconcile_pending_notes")
    await fire_trigger(maker, _registry(), str(by_pipeline["reconcile_pending_notes"].id))
    assert await _jobs_of_kind(maker, "reconcile_pending_notes") == before + 1


async def test_seeded_geofence_sweep_exists_and_is_fireable(maker: async_sessionmaker) -> None:
    """Migration 0064 seeds the geofence reconciler as a recurring (900s), manual,
    schedule-bound trigger. The pipeline must resolve through the in-code registry
    (no DispatchResolutionError) and firing it enqueues a geofence_sweep job."""
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        row = (
            await s.execute(
                text(
                    "SELECT t.id, s.interval_seconds FROM app.triggers t"
                    " JOIN app.schedules s ON s.id = t.on_schedule_id"
                    " WHERE t.manual AND t.pipeline = 'geofence_sweep'"
                )
            )
        ).one()
    assert row.interval_seconds == 900
    before = await _jobs_of_kind(maker, "geofence_sweep")
    fired = await fire_trigger(maker, _registry(), str(row.id))
    assert fired.pipeline == "geofence_sweep"
    assert await _jobs_of_kind(maker, "geofence_sweep") == before + 1


async def test_dropped_ingest_event_self_heals_and_is_idempotent(
    maker: async_sessionmaker,
) -> None:
    """The core guarantee: a note stuck in ingest_state='pending' with NO ingest
    job and NO event (a dropped best-effort enqueue) gets an ingest_note job when
    the reconciler runs — exactly once, and re-running never double-enqueues (E4).

    This drives the reconciler the way the schedule/trigger does: firing the
    trigger enqueues a reconcile_pending_notes job, whose handler is the backfill.
    Here we fire the trigger (proving the wiring) and then run the handler (proving
    the reconciliation), since the worker loop that would claim the reconcile job
    is not running in this test."""
    note_id = await _seed_note(
        maker, ingest_state="pending", integration_state="pending_integration"
    )
    ids = await _seed_schedule(
        maker, action="reconcile_pending_notes", next_run_at=NOW - timedelta(minutes=1)
    )

    # Firing the trigger enqueues exactly one reconcile_pending_notes job (the
    # schedule/Ops path), and no ingest job yet — that is the handler's work.
    fired = await fire_trigger(maker, _registry(), ids["trigger"])
    assert fired.pipeline == ids["pipeline"]
    assert await _jobs_for_note(maker, "ingest_note", note_id) == 0

    # Running the reconciler handler (what the worker would do on claiming that job)
    # self-heals the dropped-event note: exactly one ingest_note job appears.
    handler = reconcile_pending_notes_handler(maker)
    await handler({})
    assert await _jobs_for_note(maker, "ingest_note", note_id) == 1

    # Idempotent: a second run does NOT double-enqueue (the backfill skips notes
    # that already have an active ingest_note job).
    await handler({})
    assert await _jobs_for_note(maker, "ingest_note", note_id) == 1


async def test_dropped_integration_event_self_heals_and_is_idempotent(
    maker: async_sessionmaker,
) -> None:
    """Same guarantee for integration: an indexed-but-unintegrated note with NO job and
    NO event gets exactly one `note_converse` job, idempotently — the note's graph
    producer since R3, which is also what flips the `integration_state` this sweep keys
    on."""
    note_id = await _seed_note(
        maker, ingest_state="indexed", integration_state="pending_integration"
    )
    ids = await _seed_schedule(
        maker, action="reconcile_pending_integration", next_run_at=NOW - timedelta(minutes=1)
    )

    fired = await fire_trigger(maker, _registry(), ids["trigger"])
    assert fired.pipeline == ids["pipeline"]
    assert await _jobs_for_note(maker, "note_converse", note_id) == 0

    handler = reconcile_pending_integration_handler(maker)
    await handler({})
    assert await _jobs_for_note(maker, "note_converse", note_id) == 1

    await handler({})
    assert await _jobs_for_note(maker, "note_converse", note_id) == 1


async def test_dropped_embed_self_heals_and_is_idempotent(
    maker: async_sessionmaker,
) -> None:
    """Track S: a note with NULL-embedding chunks and NO embed_note job (a dropped
    embed enqueue) gets exactly one embed_note job when the unembedded reconciler
    runs — and a second run never double-enqueues, because the backfill skips any
    note that already has an active embed_note job (E4)."""
    note_id = await _seed_unembedded_note(maker)
    ids = await _seed_schedule(
        maker, action="reconcile_unembedded_notes", next_run_at=NOW - timedelta(minutes=1)
    )

    # The schedule/Ops path enqueues exactly one reconcile_unembedded_notes job —
    # no embed_note job yet (that is the handler's work).
    fired = await fire_trigger(maker, _registry(), ids["trigger"])
    assert fired.pipeline == ids["pipeline"]
    assert await _jobs_for_note(maker, "embed_note", note_id) == 0

    handler = reconcile_unembedded_notes_handler(maker)
    await handler({})
    assert await _jobs_for_note(maker, "embed_note", note_id) == 1

    # Idempotent: fire twice, still one — the active embed_note job suppresses the
    # second enqueue.
    await handler({})
    assert await _jobs_for_note(maker, "embed_note", note_id) == 1


async def test_seeded_graph_rebuild_triggers_exist_and_start_is_fireable(
    maker: async_sessionmaker,
) -> None:
    """Migration 0189 seeds the corpus rebuild's two pipelines over one action. This is
    the ONLY way the owner can start a rebuild — there is no bespoke Ops route — so the
    seeded manual trigger resolving and enqueueing IS the no-terminal path (CLAUDE.md
    rule 10). The drain trigger must NOT be manual: the tick fires it on its interval
    regardless, and a manual one would render a second, identical "Run now" that does
    nothing unless a run is already open."""
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        start = (
            await s.execute(
                text(
                    "SELECT t.id, s.schedule_kind FROM app.triggers t"
                    " JOIN app.schedules s ON s.id = t.on_schedule_id"
                    " WHERE t.manual AND t.pipeline = 'graph_rebuild_start'"
                )
            )
        ).one()
        drain = (
            await s.execute(
                text(
                    "SELECT t.manual, t.enabled, s.interval_seconds FROM app.triggers t"
                    " JOIN app.schedules s ON s.id = t.on_schedule_id"
                    " WHERE t.pipeline = 'graph_rebuild_drain'"
                )
            )
        ).one()
    assert start.schedule_kind == "on_demand"  # never fires on a clock
    assert drain.manual is False
    assert drain.enabled is True
    assert drain.interval_seconds == 300

    before = await _jobs_of_kind(maker, "graph_rebuild")
    fired = await fire_trigger(maker, _registry(), str(start.id))
    assert fired.pipeline == "graph_rebuild_start"
    assert await _jobs_of_kind(maker, "graph_rebuild") == before + 1


async def test_the_tool_review_automations_are_seeded_and_fireable(
    maker: async_sessionmaker,
) -> None:
    """Migration 0318: the review runs daily on a `repeat` schedule (01:00 in the owner's
    zone, or 06:00 UTC when none is stored), enabled; the report rewrite is run-now only."""
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        rows = {
            r.pipeline: r
            for r in (
                await s.execute(
                    text(
                        "SELECT t.id::text AS id, t.pipeline, t.manual, t.enabled,"
                        " s.schedule_kind, s.schedule_freq, s.schedule_time, s.timezone,"
                        " s.next_run_at, s.enabled AS schedule_enabled"
                        " FROM app.triggers t JOIN app.schedules s ON s.id = t.on_schedule_id"
                        " WHERE t.id = ANY(cast(:ids AS uuid[]))"
                    ),
                    {"ids": [REVIEW_TRIGGER_ID, REPORT_TRIGGER_ID]},
                )
            ).all()
        }
    nightly, report = rows["nightly_tool_review"], rows["tool_review_report"]
    assert (nightly.schedule_kind, nightly.schedule_freq) == ("repeat", "daily")
    # A fresh database has no owner timezone stored, so the UTC fallback.
    assert (nightly.schedule_time, nightly.timezone) == ("06:00", "UTC")
    assert nightly.enabled and nightly.schedule_enabled and nightly.manual
    assert nightly.next_run_at is not None
    assert report.schedule_kind == "on_demand" and report.next_run_at is None and report.manual
    for trigger in (REVIEW_TRIGGER_ID, REPORT_TRIGGER_ID):
        fired = await fire_trigger(maker, _registry(), trigger, require_manual=True)
        assert len(fired.job_ids) == 1


async def test_the_nightly_theme_backgrounds_are_seeded_and_fireable(
    maker: async_sessionmaker,
) -> None:
    """Migration 0400: the chat's background pictures refresh daily at 02:30 owner-local,
    07:30 UTC with no zone set, and run-now fires them."""
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        row = (
            await s.execute(
                text(
                    "SELECT t.pipeline, t.manual, t.enabled, s.schedule_kind, s.schedule_freq,"
                    " s.schedule_time, s.timezone, s.next_run_at"
                    " FROM app.triggers t JOIN app.schedules s ON s.id = t.on_schedule_id"
                    " WHERE t.id = cast(:id AS uuid)"
                ),
                {"id": THEME_BACKGROUNDS_TRIGGER_ID},
            )
        ).one()
    assert row.pipeline == "nightly_theme_backgrounds" and row.manual and row.enabled
    assert (row.schedule_kind, row.schedule_freq) == ("repeat", "daily")
    assert (row.schedule_time, row.timezone) == ("07:30", "UTC")
    assert row.next_run_at is not None
    fired = await fire_trigger(
        maker, _registry(), THEME_BACKGROUNDS_TRIGGER_ID, require_manual=True
    )
    assert len(fired.job_ids) == 1


async def test_a_continuation_joins_its_run_and_keeps_it_open(maker: async_sessionmaker) -> None:
    """A self-continuing action's next job is a step of the same run: the run stays open
    until the whole chain ends, and a second chain merges into the queued continuation."""
    fired = await fire_trigger(maker, _registry(), REVIEW_TRIGGER_ID, require_manual=True)
    (first,) = fired.job_ids
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        # Another chain's continuation may be queued from an earlier fire in this module.
        await s.execute(
            text("UPDATE app.jobs SET status = 'done' WHERE kind = :k AND id <> :id"),
            {"k": REVIEW_ACTION, "id": first},
        )
        await s.execute(
            text("UPDATE app.jobs SET status = 'running', locked_at = now() WHERE id = :id"),
            {"id": first},
        )
    second = await enqueue_continuation(maker, queue.SYSTEM_CTX, REVIEW_ACTION, {"until": "x"})
    assert second is not None
    assert await enqueue_continuation(maker, queue.SYSTEM_CTX, REVIEW_ACTION, {}) is None
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        steps = (
            await s.execute(
                text(
                    "SELECT s.idx, s.job_id::text AS job_id, r.step_count FROM app.run_steps s"
                    " JOIN app.runs r ON r.id = s.run_id"
                    " WHERE s.run_id = (SELECT run_id FROM app.run_steps WHERE job_id = :id)"
                    " ORDER BY s.idx"
                ),
                {"id": first},
            )
        ).all()
        await s.execute(
            text("UPDATE app.jobs SET status = 'done', locked_at = NULL WHERE id = :id"),
            {"id": first},
        )
    assert [(r.idx, r.job_id) for r in steps] == [(0, first), (1, second)]
    assert steps[0].step_count == 2
    await finalize_job_step(maker, queue.SYSTEM_CTX, first, ok=True, cost_tokens=0)
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        status = (
            await s.execute(
                text(
                    "SELECT r.status FROM app.runs r JOIN app.run_steps s ON s.run_id = r.id"
                    " WHERE s.job_id = :id"
                ),
                {"id": first},
            )
        ).scalar_one()
    assert status == "running"  # the continuation is still queued
