"""Worker loop behavior with the queue faked out: claim/complete/fail wiring,
startup backfill, and engine cleanup. Real SQL behavior is integration-tested."""

import asyncio
from typing import Any

import pytest

from jbrain import model_calls, queue, worker
from jbrain.llm import gpu_guard
from jbrain.llm.residency import ResidencyError
from jbrain.queue import Job


async def _noop_progress(_note: str) -> None:
    return None


async def test_invoke_passes_only_the_extras_a_handler_declares() -> None:
    seen: dict[str, Any] = {}

    async def payload_only(payload: dict[str, Any]) -> None:
        seen["payload_only"] = payload

    async def with_ctx(payload: dict[str, Any], ctx: Any) -> None:
        seen["ctx"] = ctx

    async def with_progress(payload: dict[str, Any], *, progress: Any) -> None:
        await progress("processed 1 of 1 emails")
        seen["progress"] = progress

    notes: list[str] = []

    async def reporter(note: str) -> None:
        notes.append(note)

    await worker._invoke(payload_only, {"a": 1}, queue.SYSTEM_CTX, _noop_progress)
    assert seen["payload_only"] == {"a": 1}

    sentinel = object()
    await worker._invoke(with_ctx, {}, sentinel, _noop_progress)  # type: ignore[arg-type]
    assert seen["ctx"] is sentinel

    # A `progress`-declaring handler gets the reporter by keyword (and no ctx, since it
    # has only one positional parameter) and can drive it.
    await worker._invoke(with_progress, {}, queue.SYSTEM_CTX, reporter)
    assert notes == ["processed 1 of 1 emails"]


class FakeQueue:
    def __init__(self, jobs: list[Job] | None = None):
        self.jobs = list(jobs or [])
        self.completed: list[str] = []
        self.failed: list[tuple[str, str]] = []
        self.permanent: list[str] = []
        self.backfills = 0
        self.embed_backfills = 0
        self.integration_backfills = 0
        self.consolidate_backfills = 0
        self.predicate_sync_backfills = 0
        self.purge_backfills = 0
        self.retire_sweeps = 0
        self.backfill_error: Exception | None = None
        # Whether a non-permanent fail() burned the last attempt.
        self.fail_exhausts = False
        # (job_id, reason) for each precondition-driven defer.
        self.deferred: list[tuple[str, str]] = []

    async def claim(self, maker: Any, ctx: Any) -> Job | None:
        assert ctx is queue.SYSTEM_CTX
        return self.jobs.pop(0) if self.jobs else None

    async def defer(self, maker: Any, ctx: Any, job_id: str, delay: Any, *, reason: str) -> None:
        self.deferred.append((job_id, reason))

    async def complete(self, maker: Any, ctx: Any, job_id: str) -> None:
        self.completed.append(job_id)

    async def fail(
        self, maker: Any, ctx: Any, job_id: str, error: str, *, permanent: bool = False
    ) -> bool:
        self.failed.append((job_id, error))
        if permanent:
            self.permanent.append(job_id)
        return permanent or self.fail_exhausts

    async def backfill_pending_notes(self, maker: Any, ctx: Any) -> int:
        self.backfills += 1
        if self.backfill_error is not None:
            raise self.backfill_error
        return 0

    async def backfill_unembedded_notes(self, maker: Any, ctx: Any) -> int:
        self.embed_backfills += 1
        return 0

    async def backfill_pending_integration(self, maker: Any, ctx: Any) -> int:
        self.integration_backfills += 1
        return 0

    async def backfill_consolidate(self, maker: Any, ctx: Any) -> int:
        self.consolidate_backfills += 1
        return 0

    async def backfill_sync_predicates(self, maker: Any, ctx: Any) -> int:
        self.predicate_sync_backfills += 1
        return 0


def install(monkeypatch: pytest.MonkeyPatch, fake: FakeQueue) -> None:
    for name in (
        "claim",
        "complete",
        "fail",
        "defer",
        "backfill_pending_notes",
        "backfill_unembedded_notes",
        "backfill_pending_integration",
        "backfill_consolidate",
        "backfill_sync_predicates",
    ):
        monkeypatch.setattr(worker.queue, name, getattr(fake, name))

    # The orphan-purge sweep rides the same startup pass; SQL behavior is
    # integration-tested (test_note_purge_pg), so stub it here like the rest.
    async def fake_purge_backfill(maker):  # noqa: ANN001, ANN202
        fake.purge_backfills += 1
        return 0

    monkeypatch.setattr(worker.purge, "backfill_deleted_note_artifacts", fake_purge_backfill)

    # The open new_predicate card retirement rides the same startup pass; SQL
    # behavior is integration-tested (test_predicate_retire_pg).
    async def fake_retire_sweep(maker):  # noqa: ANN001, ANN202
        fake.retire_sweeps += 1
        return 0

    monkeypatch.setattr(worker, "retire_open_new_predicate_cards", fake_retire_sweep)


def job(
    kind: str = "ingest_note",
    payload: dict[str, Any] | None = None,
    *,
    principal_id: str | None = None,
    domain_code: str | None = None,
) -> Job:
    return Job(
        id="job-1",
        kind=kind,
        payload=payload or {"note_id": "n1"},
        attempts=0,
        max_attempts=5,
        principal_id=principal_id,
        domain_code=domain_code,
    )


async def test_process_one_runs_handler_and_completes(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeQueue([job()])
    install(monkeypatch, fake)
    seen: list[dict[str, Any]] = []

    async def handler(payload: dict[str, Any]) -> None:
        seen.append(payload)

    assert await worker.process_one(None, {"ingest_note": handler}) is True  # type: ignore[arg-type]
    assert seen == [{"note_id": "n1"}]
    assert fake.completed == ["job-1"]
    assert fake.failed == []


async def test_a_jobs_model_calls_list_under_its_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    install(monkeypatch, FakeQueue([job("triage_inbox")]))
    seen: list[model_calls.About] = []

    async def handler(payload: dict[str, Any]) -> None:
        seen.append(model_calls.current())

    assert await worker.process_one(None, {"triage_inbox": handler}) is True  # type: ignore[arg-type]
    assert seen == [
        model_calls.About(
            activity=model_calls.JOBS,
            kind="Inbox triage",
            ref="job:job-1",
            purpose="Sorting the inbox",
            walled=True,
        )
    ]
    assert model_calls.current() == model_calls.About()


def _spy_reap(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace the worker's run-reaper with a spy; returns the reaped job_ids."""
    reaped: list[str] = []

    async def spy(maker: Any, job_id: str) -> None:
        reaped.append(job_id)

    monkeypatch.setattr(worker, "_reap_idle_run", spy)
    return reaped


async def test_process_one_reaps_an_idle_sweep_run(monkeypatch: pytest.MonkeyPatch) -> None:
    # A reconcile sweep that reconciled nothing returns 0 → its 0-work run is reaped.
    fake = FakeQueue([job(kind="reconcile_pending_notes")])
    install(monkeypatch, fake)
    reaped = _spy_reap(monkeypatch)

    async def handler(_payload: dict[str, Any]) -> int:
        return 0

    assert await worker.process_one(None, {"reconcile_pending_notes": handler}) is True  # type: ignore[arg-type]
    assert fake.completed == ["job-1"]
    assert reaped == ["job-1"]


async def test_process_one_keeps_a_productive_sweep_run(monkeypatch: pytest.MonkeyPatch) -> None:
    # A reconcile sweep that enqueued work (count > 0) keeps its run.
    fake = FakeQueue([job(kind="reconcile_pending_notes")])
    install(monkeypatch, fake)
    reaped = _spy_reap(monkeypatch)

    async def handler(_payload: dict[str, Any]) -> int:
        return 3

    assert await worker.process_one(None, {"reconcile_pending_notes": handler}) is True  # type: ignore[arg-type]
    assert reaped == []


async def test_process_one_only_reaps_reapable_sweep_kinds(monkeypatch: pytest.MonkeyPatch) -> None:
    # A non-sweep handler that happens to return 0 is never reaped (kind-gated).
    fake = FakeQueue([job(kind="ingest_note")])
    install(monkeypatch, fake)
    reaped = _spy_reap(monkeypatch)

    async def handler(_payload: dict[str, Any]) -> int:
        return 0

    assert await worker.process_one(None, {"ingest_note": handler}) is True  # type: ignore[arg-type]
    assert reaped == []


async def test_unstamped_job_runs_under_system_ctx(monkeypatch: pytest.MonkeyPatch) -> None:
    """The six shipped kinds carry no stamp: the worker runs them under SYSTEM_CTX
    exactly as before — the regression guard for E1 not touching system jobs."""
    fake = FakeQueue([job()])
    install(monkeypatch, fake)
    seen_ctx: list[Any] = []

    async def handler(payload: dict[str, Any], ctx: Any) -> None:  # opts into the ctx
        seen_ctx.append(ctx)

    assert await worker.process_one(None, {"ingest_note": handler}) is True  # type: ignore[arg-type]
    assert seen_ctx == [queue.SYSTEM_CTX]
    assert fake.completed == ["job-1"]


async def test_stamped_job_runs_under_narrowed_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    """A stamped job's handler runs under the narrowed (owner_scoped + single-domain)
    context built from the stamp, not the all-domains SYSTEM_CTX (E1)."""
    fake = FakeQueue([job(principal_id="prince-1", domain_code="health")])
    install(monkeypatch, fake)
    seen_ctx: list[Any] = []

    async def handler(payload: dict[str, Any], ctx: Any) -> None:
        seen_ctx.append(ctx)

    assert await worker.process_one(None, {"ingest_note": handler}) is True  # type: ignore[arg-type]
    assert len(seen_ctx) == 1
    ctx = seen_ctx[0]
    assert ctx is not queue.SYSTEM_CTX
    assert ctx.owner_scoped is True
    assert ctx.principal_id == "prince-1"
    assert tuple(ctx.domain_scopes) == ("health",)
    assert fake.completed == ["job-1"]


async def test_partial_stamp_fails_closed_without_running_handler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A half-stamped job (principal set, domain dropped) is failed PERMANENTLY and
    the handler never runs — no silent widening to SYSTEM_CTX (fail-closed E1)."""
    fake = FakeQueue([job(principal_id="prince-1", domain_code=None)])
    install(monkeypatch, fake)
    ran = False

    async def handler(payload: dict[str, Any]) -> None:
        nonlocal ran
        ran = True

    assert await worker.process_one(None, {"ingest_note": handler}) is True  # type: ignore[arg-type]
    assert ran is False  # the handler was never invoked
    assert fake.completed == []
    assert fake.permanent == ["job-1"]  # failed permanently, not retried


async def test_resolve_exec_context_maps_stamp_to_scope() -> None:
    """The pure mapping the worker uses: unstamped → SYSTEM_CTX, stamped → narrowed."""
    assert worker.resolve_exec_context(job()) is queue.SYSTEM_CTX
    scoped = worker.resolve_exec_context(job(principal_id="p", domain_code="finance"))
    assert scoped is not queue.SYSTEM_CTX
    assert scoped.owner_scoped is True and tuple(scoped.domain_scopes) == ("finance",)


async def test_process_one_fails_job_when_handler_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeQueue([job()])
    install(monkeypatch, fake)

    async def handler(payload: dict[str, Any]) -> None:
        raise RuntimeError("pdf exploded")

    assert await worker.process_one(None, {"ingest_note": handler}) is True  # type: ignore[arg-type]
    assert fake.completed == []
    assert fake.failed == [("job-1", "RuntimeError('pdf exploded')")]


async def test_process_one_fails_permanently_on_permanent_job_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeQueue([job(kind="integrate_note")])
    install(monkeypatch, fake)

    async def handler(payload: dict[str, Any]) -> None:
        raise queue.PermanentJobError("malformed extraction after re-ask")

    assert await worker.process_one(None, {"integrate_note": handler}) is True  # type: ignore[arg-type]
    assert fake.completed == []
    assert fake.permanent == ["job-1"]


def install_run_step_spy(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, bool]]:
    """`_finalize_run_step` swallows every exception and `maker` is None in these tests, so
    without a spy BOTH directions of the run-step half are unfalsifiable: dropping the close
    from the permanent branch, and adding one to the defer branch, each pass silently."""
    calls: list[tuple[str, bool]] = []

    async def spy(
        maker: Any, ctx: Any, job_id: str, *, ok: bool, cost_tokens: int, detail: Any
    ) -> None:
        calls.append((job_id, ok))

    monkeypatch.setattr(worker, "finalize_job_step", spy)
    return calls


def install_fallback_spy(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    async def spy(maker: Any, attachment_id: str) -> str | None:
        calls.append(attachment_id)
        return "fallback-job"

    monkeypatch.setattr(worker.ocr, "enqueue_analysis_fallback", spy)
    return calls


async def boom_handler(payload: dict[str, Any]) -> None:
    raise RuntimeError("vision call kept failing")


async def test_exhausted_ocr_job_triggers_analysis_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeQueue([job(kind="ocr_attachment", payload={"attachment_id": "att-1"})])
    fake.fail_exhausts = True
    install(monkeypatch, fake)
    calls = install_fallback_spy(monkeypatch)

    assert await worker.process_one(None, {"ocr_attachment": boom_handler}) is True  # type: ignore[arg-type]
    assert calls == ["att-1"]


async def test_permanent_ocr_failure_also_triggers_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeQueue([job(kind="ocr_attachment", payload={"attachment_id": "att-2"})])
    install(monkeypatch, fake)
    calls = install_fallback_spy(monkeypatch)

    async def permanent(payload: dict[str, Any]) -> None:
        raise queue.PermanentJobError("oversized after all")

    assert await worker.process_one(None, {"ocr_attachment": permanent}) is True  # type: ignore[arg-type]
    assert fake.permanent == ["job-1"]
    assert calls == ["att-2"]


async def test_exhausted_transcribe_job_triggers_analysis_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The audio twin of the OCR fallback: a permanently-failed transcription must
    # not strand its note unanalyzed (worker._after_exhaustion spans both kinds).
    fake = FakeQueue([job(kind="transcribe_attachment", payload={"attachment_id": "att-a"})])
    fake.fail_exhausts = True
    install(monkeypatch, fake)
    calls = install_fallback_spy(monkeypatch)

    assert await worker.process_one(None, {"transcribe_attachment": boom_handler}) is True  # type: ignore[arg-type]
    assert calls == ["att-a"]


async def test_non_exhausted_ocr_failure_does_not_fall_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Retries remain: the job will run again, so analysis must keep waiting.
    fake = FakeQueue([job(kind="ocr_attachment", payload={"attachment_id": "att-3"})])
    install(monkeypatch, fake)
    calls = install_fallback_spy(monkeypatch)

    assert await worker.process_one(None, {"ocr_attachment": boom_handler}) is True  # type: ignore[arg-type]
    assert fake.failed and calls == []


async def test_exhausted_non_ocr_job_does_not_fall_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeQueue([job(kind="integrate_note")])
    fake.fail_exhausts = True
    install(monkeypatch, fake)
    calls = install_fallback_spy(monkeypatch)

    assert await worker.process_one(None, {"integrate_note": boom_handler}) is True  # type: ignore[arg-type]
    assert calls == []


async def test_process_one_fails_unknown_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeQueue([job(kind="mystery")])
    install(monkeypatch, fake)
    assert await worker.process_one(None, {}) is True  # type: ignore[arg-type]
    assert fake.failed and "mystery" in fake.failed[0][1]


async def test_process_one_reports_idle_queue(monkeypatch: pytest.MonkeyPatch) -> None:
    install(monkeypatch, FakeQueue())
    assert await worker.process_one(None, {}) is False  # type: ignore[arg-type]


def _gated_registry() -> Any:
    """A registry with one action that declares a precondition named 'gate'."""
    from jbrain.workflow.registry import ActionSpec, build_registry

    return build_registry(
        [ActionSpec(name="triage_inbox", version=1, handler="triage_inbox", precondition="gate")]
    )


async def test_unmet_precondition_defers_without_running_or_failing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jbrain.workflow.preconditions import PreconditionResult

    fake = FakeQueue([job(kind="triage_inbox")])
    install(monkeypatch, fake)
    ran = False

    async def handler(_payload: dict[str, Any]) -> None:
        nonlocal ran
        ran = True

    async def gate() -> PreconditionResult:
        return PreconditionResult(met=False, reason="local model 'x' not loaded")

    assert (
        await worker.process_one(
            None,  # type: ignore[arg-type]
            {"triage_inbox": handler},
            registry=_gated_registry(),
            preconditions={"gate": gate},
        )
        is True
    )
    # Deferred, not run — and never marked complete or failed (no attempt burned).
    assert ran is False
    assert fake.deferred == [("job-1", "local model 'x' not loaded")]
    assert fake.completed == [] and fake.failed == []


async def test_met_precondition_runs_the_handler(monkeypatch: pytest.MonkeyPatch) -> None:
    from jbrain.workflow.preconditions import PreconditionResult

    fake = FakeQueue([job(kind="triage_inbox")])
    install(monkeypatch, fake)
    ran = False

    async def handler(_payload: dict[str, Any]) -> None:
        nonlocal ran
        ran = True

    async def gate() -> PreconditionResult:
        return PreconditionResult(met=True)

    assert (
        await worker.process_one(
            None,  # type: ignore[arg-type]
            {"triage_inbox": handler},
            registry=_gated_registry(),
            preconditions={"gate": gate},
        )
        is True
    )
    assert ran is True
    assert fake.completed == ["job-1"]
    assert fake.deferred == []


async def test_run_loop_backfills_once_then_polls(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeQueue([job()])
    install(monkeypatch, fake)
    done: list[str] = []

    async def handler(payload: dict[str, Any]) -> None:
        done.append(payload["note_id"])

    sleeps = 0

    async def fake_sleep(seconds: float) -> None:
        nonlocal sleeps
        sleeps += 1
        if sleeps >= 2:  # let it idle twice to prove backfill doesn't repeat
            raise asyncio.CancelledError

    monkeypatch.setattr(worker.asyncio, "sleep", fake_sleep)
    with pytest.raises(asyncio.CancelledError):
        await worker.run_loop(None, {"ingest_note": handler})  # type: ignore[arg-type]
    assert done == ["n1"]
    assert fake.backfills == 1
    # Embed/integration/purge backfills all ride the same once-per-boot pass.
    assert fake.embed_backfills == 1
    assert fake.integration_backfills == 1
    assert fake.purge_backfills == 1
    assert fake.consolidate_backfills == 1
    assert fake.retire_sweeps == 1
    assert fake.predicate_sync_backfills == 1


async def test_run_loop_samples_and_maintains_metrics_when_supervisor_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeQueue()
    install(monkeypatch, fake)
    calls: dict[str, Any] = {"samples": 0, "rollup_windows": [], "prunes": 0}

    async def fake_sample(
        maker: Any,
        ctx: Any,
        client: Any,
        token: str,
        *,
        tracker: Any = None,
        now_s: Any = None,
        containers: bool = True,
    ) -> bool:
        assert ctx is queue.SYSTEM_CTX
        assert isinstance(tracker, worker.ops_metrics.RateTracker)
        calls["samples"] += 1
        return True

    async def fake_rollup(maker: Any, ctx: Any, *, window: Any) -> int:
        calls["rollup_windows"].append(window)
        return 0

    async def fake_prune(maker: Any, ctx: Any) -> tuple[int, int, int]:
        calls["prunes"] += 1
        return (0, 0, 0)

    monkeypatch.setattr(worker.ops_metrics, "sample_once", fake_sample)
    monkeypatch.setattr(worker.ops_metrics, "rollup", fake_rollup)
    monkeypatch.setattr(worker.ops_metrics, "prune", fake_prune)
    # Pin the clock past both intervals so the first iteration fires deterministically:
    # last_maintenance starts at 0, and a freshly-booted runner's real
    # monotonic() can be < the 300s maintenance interval (the CI-vs-local difference).
    monkeypatch.setattr(worker.time, "monotonic", lambda: 1_000_000.0)

    real_sleep = asyncio.sleep

    async def fake_sleep(seconds: float) -> None:
        await real_sleep(0)  # the sampler's own task takes its first reading
        raise asyncio.CancelledError

    monkeypatch.setattr(worker.asyncio, "sleep", fake_sleep)
    with pytest.raises(asyncio.CancelledError):
        await worker.run_loop(
            None,  # type: ignore[arg-type]
            {},
            supervisor_client=object(),  # type: ignore[arg-type]
            supervisor_token="t",
        )
    # First pass samples once and runs the boot maintenance (full-window rollup).
    assert calls["samples"] == 1
    assert calls["rollup_windows"] == [worker.ops_metrics.BOOT_ROLLUP_WINDOW]
    assert calls["prunes"] == 1


async def test_run_loop_skips_metrics_without_supervisor(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeQueue()
    install(monkeypatch, fake)
    sampled = False

    async def fake_sample(*args: Any, **kwargs: Any) -> bool:
        nonlocal sampled
        sampled = True
        return True

    monkeypatch.setattr(worker.ops_metrics, "sample_once", fake_sample)

    async def fake_sleep(seconds: float) -> None:
        raise asyncio.CancelledError

    monkeypatch.setattr(worker.asyncio, "sleep", fake_sleep)
    with pytest.raises(asyncio.CancelledError):
        await worker.run_loop(None, {})  # type: ignore[arg-type]
    assert sampled is False  # no supervisor client -> no sampling


async def test_the_host_is_sampled_while_a_long_job_holds_the_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sampled between jobs, a three-minute tool-use review left one reading per job and the
    6h graph drew gaps through the night's busiest stretch (owner, 2026-12-16)."""
    fake = FakeQueue([job()])
    install(monkeypatch, fake)
    samples = 0
    real_sleep = asyncio.sleep

    async def fake_sample(*_a: Any, **_k: Any) -> bool:
        nonlocal samples
        samples += 1
        return True

    async def tick(_seconds: float) -> None:
        await real_sleep(0)

    async def long_job(_payload: dict[str, Any]) -> None:
        for _ in range(20):
            await real_sleep(0)
        raise asyncio.CancelledError  # end the loop from inside the job

    monkeypatch.setattr(worker.ops_metrics, "sample_once", fake_sample)
    monkeypatch.setattr(worker, "_sampler_sleep", tick)
    with pytest.raises(asyncio.CancelledError):
        await worker.run_loop(
            None,  # type: ignore[arg-type]
            {"ingest_note": long_job},
            supervisor_client=object(),  # type: ignore[arg-type]
            supervisor_token="t",
        )
    assert samples > 1  # read again and again while the one job ran


async def test_container_memory_is_read_every_sixth_sample(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Docker stats is the slow part of a reading; at 5 s it would run back to back, so it
    keeps the old 30 s pace while the cheap host numbers go six times faster."""
    flags: list[bool] = []
    real_sleep = asyncio.sleep

    async def fake_sample(*_a: Any, containers: bool = True, **_k: Any) -> bool:
        flags.append(containers)
        if len(flags) == 13:
            raise asyncio.CancelledError
        return True

    async def tick(_seconds: float) -> None:
        await real_sleep(0)

    monkeypatch.setattr(worker.ops_metrics, "sample_once", fake_sample)
    monkeypatch.setattr(worker, "_sampler_sleep", tick)
    with pytest.raises(asyncio.CancelledError):
        await worker._sample_metrics_forever(
            None,  # type: ignore[arg-type]
            object(),  # type: ignore[arg-type]
            "t",
        )
    assert [i for i, c in enumerate(flags) if c] == [0, 6, 12]


async def test_sample_metrics_safely_swallows_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom(*args: Any, **kwargs: Any) -> bool:
        raise ConnectionError("supervisor down")

    monkeypatch.setattr(worker.ops_metrics, "sample_once", boom)
    # Must not raise — a supervisor blip is a missed sample, not a worker crash.
    await worker._sample_metrics_safely(
        None,  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        "t",
        worker.ops_metrics.RateTracker(),
    )


async def test_run_loop_survives_transient_errors_and_retries_backfill(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeQueue()
    fake.backfill_error = ConnectionError("db down")
    install(monkeypatch, fake)

    async def fake_sleep(seconds: float) -> None:
        if fake.backfills >= 2:
            raise asyncio.CancelledError
        if fake.backfills == 1:
            fake.backfill_error = None  # DB came back

    monkeypatch.setattr(worker.asyncio, "sleep", fake_sleep)
    with pytest.raises(asyncio.CancelledError):
        await worker.run_loop(None, {})  # type: ignore[arg-type]
    # First attempt failed, the loop kept going and the retry succeeded.
    assert fake.backfills == 2


async def test_run_registers_all_job_handlers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeEngine:
        async def dispose(self) -> None:
            pass

    captured: dict[str, Any] = {}

    async def capture(
        maker: Any, handlers: Any, registry: Any = None, settings: Any = None, **_: Any
    ) -> None:
        captured.update(handlers)
        raise asyncio.CancelledError

    monkeypatch.setattr(worker, "create_async_engine", lambda url: FakeEngine())
    monkeypatch.setattr(worker, "run_loop", capture)
    with pytest.raises(asyncio.CancelledError):
        await worker.run()
    assert set(captured) == {
        "ingest_note",
        "embed_note",
        # The note conversation (AGENT_INGEST_REWRITE.md) — in-code only, not in
        # ACTION_SPECS / the app.actions seed; migration 0194 seeds its note.ingested
        # trigger, and since R4 took `integrate_note` it is the note's one producer.
        "note_converse",
        "ocr_attachment",
        # The audio sibling of ocr_attachment — in-code only, not in ACTION_SPECS /
        # the app.actions seed (docs/archive/WHISPER_TRANSCRIPTION_PLAN.md).
        "transcribe_attachment",
        # The video sibling — in-code only, not in ACTION_SPECS / the app.actions
        # seed (docs/archive/VIDEO_ANALYSIS_PLAN.md).
        "analyze_video_attachment",
        # The URL sibling of analyze_video_attachment — a deferred analyze_stream kicks
        # it (in-code only, DEFERRED_TOOL_CALLS_PLAN.md P2).
        "analyze_stream_url",
        # The external-source (analyzed-video corpus) embedder — in-code only, not in
        # ACTION_SPECS / the app.actions seed (docs/plans/EXTERNAL_VIDEO_INGESTION_PLAN.md).
        "embed_external_source",
        # The research-report corpus embedder (the deep-research report library) —
        # in-code only, not in ACTION_SPECS / the app.actions seed
        # (docs/plans/DEEP_RESEARCH_TOOL_PLAN.md).
        "embed_research_report",
        # Its sibling: the LLM-generated report display title (migration 0141).
        "title_research_report",
        "consolidate_predicates",
        "sync_predicates",
        # The purge sweep is now a fireable action (Phase-5 Track B).
        "purge_deleted_artifacts",
        # The three boot self-heal backfills are now fireable actions too (Phase-5
        # Wave 2 + Track S — the dropped-event safety net): boot + schedule + on-demand.
        "reconcile_pending_notes",
        "reconcile_pending_integration",
        "reconcile_unembedded_notes",
        # The geofence reconciler backstop (Phase 7 Wave 3c) — in-code only, not in
        # ACTION_SPECS / the app.actions seed; a migration seeds its schedule.
        "geofence_sweep",
        # The research-report expiry sweep (REPORT_EXPIRY_PLAN.md) — in-code only, not in
        # ACTION_SPECS / the app.actions seed; a migration seeds its nightly schedule.
        "expire_research_reports",
        # Phase-6 hygiene sweeps — in-code only (a migration seeds the schedules).
        "entity_hygiene",
        "reembed_stale",
        "tag_consolidate",
        # The corpus entity-graph rebuild (analysis/rebuild.py) — in-code only; a
        # migration seeds its manual start trigger and its drain schedule.
        "graph_rebuild",
        # The wiki builder (Phase-6 Wave C2a) — four in-code actions, likewise not
        # in ACTION_SPECS / the app.actions seed.
        "wiki_refresh",
        "wiki_rebuild",
        "wiki_reindex",
        "wiki_prune",
        # The wiki health sweep (docs/archive/WIKI_LINT_PLAN.md) — a fifth in-code wiki
        # action, standalone from the four builder actions; a migration seeds its schedule.
        "wiki_lint",
        # The archivist's inbox-triage sweep — in-code only, not in ACTION_SPECS /
        # the app.actions seed; a migration seeds its schedule
        # (docs/archive/EMAIL_ARCHIVIST_PLAN.md).
        "triage_inbox",
        # The two-stage EMR import (docs/plans/EMR_IMPORT_PLAN.md) — in-code only, not
        # in ACTION_SPECS / the app.actions seed; migration 0122 seeds its triggers.
        "emr_import",
        "emr_parse",
        # The food tracker's meal estimate (docs/plans/FOOD_TRACKER_PLAN.md) — in-code
        # only; /api/food enqueues it directly, narrowed to health.
        "food_estimate",
        # What was left of a counted meal, from its after photo (FOOD_TRACKER_PLAN.md F9).
        "food_leftovers",
        # A counted meal recounted from the owner's correction (FOOD_TRACKER_PLAN.md F9b).
        "food_adjust",
        # The card scan (docs/plans/CARD_VALUES_PLAN.md) — in-code only; /api/cards enqueues
        # it directly, narrowed to general.
        "card_scan",
        # The tool-use review (docs/reference/TOOL_USE_REVIEW.md) — in-code only; migration
        # 0318 seeds its nightly schedule and the report's manual trigger.
        "review_tool_use",
        "write_tool_review_report",
        # The chat's nightly background pictures (theme_backgrounds.py) — in-code only;
        # migration 0400 seeds its schedule.
        "refresh_theme_backgrounds",
    }


async def test_run_wires_residency_admission_into_the_router(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The worker's router MUST carry the residency evict-to-make-room hook, exactly like
    the API's. llama-swap runs every model in one `swap: false` group (it never self-evicts),
    so a local load with no `local_admit` co-loads the new model beside the resident one and
    hard-locks the unified-memory box — which is what crashed a deferred video analysis when
    it swapped from the vision model to the reasoning model. This pins the wiring so the hook
    can't silently go missing again."""
    from jbrain.llm.residency import ResidencyCoordinator

    class FakeEngine:
        async def dispose(self) -> None:
            pass

    captured: dict[str, Any] = {}
    real_build = worker.build_router

    def spy_build(*args: Any, **kwargs: Any) -> Any:
        captured.update(kwargs)
        return real_build(*args, **kwargs)

    async def stop(*_a: Any, **_k: Any) -> None:
        raise asyncio.CancelledError

    monkeypatch.setattr(worker, "create_async_engine", lambda url: FakeEngine())
    monkeypatch.setattr(worker, "build_router", spy_build)
    monkeypatch.setattr(worker, "run_loop", stop)
    with pytest.raises(asyncio.CancelledError):
        await worker.run()

    residency = captured.get("residency")
    assert residency is not None, "worker router built without residency admission (OOM risk)"
    # It's a real coordinator (its ensure_room is what the router admits through), so a
    # local load actually evicts to hold the free-RAM floor.
    assert isinstance(residency, ResidencyCoordinator)


async def test_run_disposes_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeEngine:
        disposed = False

        async def dispose(self) -> None:
            self.disposed = True

    engine = FakeEngine()
    monkeypatch.setattr(worker, "create_async_engine", lambda url: engine)
    monkeypatch.setattr(worker, "async_sessionmaker", lambda eng, **kw: object())

    async def boom(
        maker: Any, handlers: Any, registry: Any = None, settings: Any = None, **_: Any
    ) -> None:
        raise asyncio.CancelledError

    monkeypatch.setattr(worker, "run_loop", boom)
    with pytest.raises(asyncio.CancelledError):
        await worker.run()
    assert engine.disposed


async def test_transient_no_room_defers_without_burning_an_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A DEFERRED refusal means the box is full NOW — waiting is the right answer."""
    fake = FakeQueue([job(kind="integrate_note")])
    install(monkeypatch, fake)

    async def handler(_payload: dict[str, Any]) -> None:
        raise gpu_guard.GpuBudgetError("no room right now")

    steps = install_run_step_spy(monkeypatch)

    assert await worker.process_one(None, {"integrate_note": handler}) is True  # type: ignore[arg-type]
    assert fake.deferred == [("job-1", "GpuBudgetError('no room right now')")]
    assert fake.completed == [] and fake.failed == [] and fake.permanent == []
    # "The run step stays open (the job isn't done)" — worker.py's own invariant. Closing it on
    # a defer would show a job that is merely waiting as a finished failure.
    assert steps == []


async def test_a_capacity_refusal_does_not_degrade_the_note_to_body_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`_after_exhaustion`'s fallbacks discard an attachment's text and analyze the body alone.
    They are for work that will NEVER finish. A capacity refusal is not that: the declaration
    behind it is built from the owner's own window/slot settings, so raising slots in the PWA
    would otherwise strip OCR text from every affected note on the very first refusal."""
    fake = FakeQueue([job(kind="ocr_attachment", payload={"attachment_id": "att-1"})])
    install(monkeypatch, fake)
    fallbacks = install_fallback_spy(monkeypatch)
    recorded: list[tuple[str, str, str | None]] = []

    async def _spy(kind: str, subject: str, *, detail: str | None = None, **kw: object) -> None:
        recorded.append((kind, subject, detail))

    monkeypatch.setattr(worker.box_events, "record", _spy)

    async def handler(_payload: dict[str, Any]) -> None:
        raise gpu_guard.GpuBudgetError("needs 200.0 GB, box has 118.0", permanent=True)

    assert await worker.process_one(None, {"ocr_attachment": handler}) is True  # type: ignore[arg-type]
    assert fake.permanent == ["job-1"]
    assert fallbacks == [], "the attachment's text must not be discarded over a capacity refusal"
    # The DETAIL is the payload, not decoration: this event exists precisely because the only
    # other trace of the failure is `app.jobs.last_error`, which nothing projects.
    assert recorded == [("job_refused_no_room", "ocr_attachment", "needs 200.0 GB, box has 118.0")]


async def test_an_ordinary_exhausted_ocr_job_still_falls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The companion: the carve-out above must not have disabled the fallback in general."""
    fake = FakeQueue([job(kind="ocr_attachment", payload={"attachment_id": "att-1"})])
    fake.fail_exhausts = True
    install(monkeypatch, fake)
    fallbacks = install_fallback_spy(monkeypatch)

    assert await worker.process_one(None, {"ocr_attachment": boom_handler}) is True  # type: ignore[arg-type]
    assert fallbacks == ["att-1"]


async def test_a_model_that_never_fits_fails_instead_of_deferring_forever(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """INFEASIBLE is not a wait. The request exceeds the pool's whole usable capacity, so no
    eviction can ever satisfy it — deferring would re-attempt a condition that cannot arrive."""
    fake = FakeQueue([job(kind="integrate_note")])
    install(monkeypatch, fake)

    async def handler(_payload: dict[str, Any]) -> None:
        raise gpu_guard.GpuBudgetError("needs 200.0 GB, box has 118.0", permanent=True)

    steps = install_run_step_spy(monkeypatch)

    assert await worker.process_one(None, {"integrate_note": handler}) is True  # type: ignore[arg-type]
    assert fake.deferred == []
    assert fake.permanent == ["job-1"]
    # The recorded text is the ONLY durable trace: `app.jobs.last_error` is projected on no
    # owner surface, so a canned message here loses the model and the sizes for good.
    assert fake.failed == [
        ("job-1", "GpuBudgetError('needs 200.0 GB, box has 118.0')"),
    ]
    # The run step must CLOSE — a permanently failed job left open shows as forever-running.
    assert steps == [("job-1", False)]


async def test_a_residency_refusal_still_defers(monkeypatch: pytest.MonkeyPatch) -> None:
    """The permanence carve-out is GpuBudgetError-only: ResidencyError has no such flag, and
    reading one off it via getattr would silently make every future error type permanent."""
    fake = FakeQueue([job(kind="integrate_note")])
    install(monkeypatch, fake)

    async def handler(_payload: dict[str, Any]) -> None:
        exc = ResidencyError("code mode holds the box")
        # A `permanent` attribute on a NON-GpuBudgetError. The guard is deliberately an
        # isinstance test, not `getattr(exc, "permanent", False)` — the getattr form would
        # hand every future exception type the power to end a job permanently by accident.
        exc.permanent = True  # type: ignore[attr-defined]
        raise exc

    assert await worker.process_one(None, {"integrate_note": handler}) is True  # type: ignore[arg-type]
    assert fake.deferred == [("job-1", "ResidencyError('code mode holds the box')")]
    assert fake.permanent == []


async def test_a_call_too_long_for_its_slot_fails_the_job_for_good(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The same input meets the same slot cap on every attempt, so retrying only burns the
    budget; the box event is the owner's only trace of a directly-enqueued job."""
    from jbrain.llm.slot_roles import SlotCapError, SlotRole

    fake = FakeQueue([job(kind="ocr_attachment", payload={"attachment_id": "att-1"})])
    install(monkeypatch, fake)
    fallbacks = install_fallback_spy(monkeypatch)
    steps = install_run_step_spy(monkeypatch)
    recorded: list[tuple[str, str]] = []

    async def _spy(kind: str, subject: str, **kw: object) -> None:
        recorded.append((kind, subject))

    monkeypatch.setattr(worker.box_events, "record", _spy)

    async def handler(_payload: dict[str, Any]) -> None:
        raise SlotCapError(SlotRole.INGEST, cap=131_072, prompt_tokens=200_000, max_tokens=4_096)

    assert await worker.process_one(None, {"ocr_attachment": handler}) is True  # type: ignore[arg-type]
    assert fake.permanent == ["job-1"]
    assert recorded == [("job_too_long_for_slot", "ocr_attachment")]
    assert steps == [("job-1", False)]
    # Unlike a capacity refusal this input will never fit, so the note's fallback runs.
    assert fallbacks == ["att-1"]
