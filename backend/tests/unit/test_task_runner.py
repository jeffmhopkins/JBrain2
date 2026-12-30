"""The TaskRunner (tasks/runner.py) with fakes on every collaborator — the orchestration
(session → run → transcript → run record), the persona firewall, and the fail-closed
error path, with no DB and no LLM."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from jbrain import model_calls
from jbrain.agent.health_pass import HEALTH_TOOLS, HealthStatsPass
from jbrain.agent.location_pass import LOCATION_TOOLS, LocationPass
from jbrain.agent.loop import AgentResult
from jbrain.agent.session import AgentSessionInfo
from jbrain.db.session import SessionContext
from jbrain.notify import NotifyBus
from jbrain.tasks.allowances import TOOL_GROUPS, WINDOW_S, TaskAllowances
from jbrain.tasks.repo import TaskInfo
from jbrain.tasks.runner import STOPPED_ERROR, ExecutedTurn, TaskRunner

NOW = datetime(2026, 6, 24, 12, tzinfo=UTC)
OWNER = SessionContext(principal_id="11111111-1111-1111-1111-111111111111", principal_kind="owner")


def _task(**over: object) -> TaskInfo:
    base: dict[str, object] = dict(
        id="task-1",
        principal_id=OWNER.principal_id,
        group_id=None,
        position=0,
        name="Morning brief",
        prompt="Give me the news.",
        agent="jerv",
        domain_scopes=(),
        schedule_kind="repeat",
        schedule_freq="daily",
        schedule_days=(),
        schedule_time="07:00",
        run_at=None,
        timezone="UTC",
        enabled=True,
        notify_push=True,
        home_card=True,
        next_run_at=None,
        last_run_at=None,
        created_at=NOW,
        updated_at=NOW,
    )
    base.update(over)
    return TaskInfo(**base)  # type: ignore[arg-type]


class FakeSessions:
    food_off: list[str]

    async def set_food_log(self, ctx, session_id, on):  # type: ignore[no-untyped-def]
        if not on:
            self.food_off.append(session_id)
        return True

    def __init__(self) -> None:
        self.food_off = []
        self.created: list[dict] = []
        self.touched: list[str] = []

    async def create(self, ctx, *, domain_scopes, title, agent, origin, searchable):  # type: ignore[no-untyped-def]
        self.created.append(
            {
                "scopes": tuple(domain_scopes),
                "title": title,
                "agent": agent,
                "origin": origin,
                "searchable": searchable,
            }
        )
        return AgentSessionInfo(
            id="sess-1",
            title=title,
            status="active",
            domain_scopes=tuple(domain_scopes),
            subject_ids=(),
            created_at=NOW,
            last_active_at=NOW,
            agent=agent,
        )

    async def touch(self, ctx, session_id):  # type: ignore[no-untyped-def]
        self.touched.append(session_id)


class FakeRunlog:
    def __init__(self) -> None:
        self.finished: list[dict] = []

    async def start(self, ctx, *, session_id, prompt_version):  # type: ignore[no-untyped-def]
        return "run-1"

    def bound(self, ctx, run_id):  # type: ignore[no-untyped-def]
        return object()

    async def finish(self, ctx, run_id, *, status, stop_reason, step_count, cost_tokens):  # type: ignore[no-untyped-def]
        self.finished.append({"status": status, "steps": step_count, "cost": cost_tokens})


class FakeTranscript:
    def __init__(self) -> None:
        self.recorded: list[dict] = []

    async def record_exchange(  # type: ignore[no-untyped-def]
        self, ctx, *, session_id, run_id, user_text, assistant_text, tools, reasoning=""
    ):
        self.recorded.append(
            {"user": user_text, "assistant": assistant_text, "tools": tools, "reasoning": reasoning}
        )
        return "turn-1"


class FakeRuns:
    def __init__(self) -> None:
        self.started: list[dict] = []
        self.finished: list[dict] = []

    async def start(self, ctx, *, task_id, principal_id, session_id, run_id, trigger):  # type: ignore[no-untyped-def]
        self.started.append({"task_id": task_id, "trigger": trigger, "session_id": session_id})
        return "trun-1"

    async def finish(self, ctx, run_id, *, status, summary, error, step_count, cost_tokens):  # type: ignore[no-untyped-def]
        self.finished.append({"status": status, "summary": summary, "error": error})


class FakeExecutor:
    def __init__(self, executed: ExecutedTurn | None = None, boom: bool = False) -> None:
        self._executed = executed or ExecutedTurn(
            result=AgentResult(
                text="Here is the news.", stop_reason="end_turn", steps=2, cost_tokens=10
            ),
            tools=[{"id": "t1", "name": "web_search", "ok": True}],
            reasoning="Let me check the headlines.",
        )
        self._boom = boom
        self.calls: list[dict] = []

    async def run_turn(self, *, read_scopes, agent_session_id, root_tree=False, **_):  # type: ignore[no-untyped-def]
        self.calls.append(
            {"scopes": tuple(read_scopes), "session": agent_session_id, "root_tree": root_tree}
        )
        if self._boom:
            raise RuntimeError("model exploded")
        return self._executed


def _runner(  # type: ignore[no-untyped-def]
    *,
    sessions=None,
    runlog=None,
    transcript=None,
    runs=None,
    executor=None,
    notify=None,
) -> TaskRunner:
    return TaskRunner(
        sessions=sessions or FakeSessions(),  # type: ignore[arg-type]
        runlog=runlog or FakeRunlog(),  # type: ignore[arg-type]
        transcript=transcript or FakeTranscript(),  # type: ignore[arg-type]
        runs=runs or FakeRuns(),  # type: ignore[arg-type]
        executor=executor or FakeExecutor(),
        notify=notify,
    )


@pytest.mark.asyncio
async def test_successful_run_records_session_transcript_and_run() -> None:
    sessions, runlog, transcript, runs = FakeSessions(), FakeRunlog(), FakeTranscript(), FakeRuns()
    runner = _runner(sessions=sessions, runlog=runlog, transcript=transcript, runs=runs)
    info = await runner.run(OWNER, _task(), trigger="manual")

    assert info.status == "done"
    assert info.summary == "Here is the news."
    assert info.session_id == "sess-1"
    assert runs.started[0]["trigger"] == "manual"
    assert runs.finished[0]["status"] == "done"
    assert runlog.finished[0] == {"status": "done", "steps": 2, "cost": 10}
    assert transcript.recorded[0]["assistant"] == "Here is the news."
    # The turn's tool steps and reasoning trace are persisted, so the session a task
    # produces replays its "Worked" / "Thought for Ns" disclosures on reopen — a
    # scheduled task used to record neither (tools=[] and no reasoning).
    assert transcript.recorded[0]["tools"] == [{"id": "t1", "name": "web_search", "ok": True}]
    assert transcript.recorded[0]["reasoning"] == "Let me check the headlines."
    assert sessions.touched == ["sess-1"]


@pytest.mark.asyncio
async def test_jerv_runs_with_empty_read_scopes() -> None:
    sessions, executor = FakeSessions(), FakeExecutor()
    runner = _runner(sessions=sessions, executor=executor)
    # The task carries a scope, but a non-KB persona must read nothing — the firewall.
    await runner.run(OWNER, _task(agent="jerv", domain_scopes=("health",)), trigger="schedule")
    assert executor.calls[0]["scopes"] == ()
    assert sessions.created[0]["scopes"] == ()


@pytest.mark.asyncio
async def test_a_runs_chat_is_marked_as_a_tasks_and_open_to_later_chats() -> None:
    sessions = FakeSessions()
    await _runner(sessions=sessions).run(OWNER, _task(agent="jerv"), trigger="schedule")
    assert (sessions.created[0]["origin"], sessions.created[0]["searchable"]) == ("task", True)


@pytest.mark.asyncio
@pytest.mark.parametrize("boom", [False, True])
async def test_a_run_holds_its_chat_until_it_is_over(boom: bool) -> None:
    held: list[bool] = []

    class Looks(FakeExecutor):
        async def run_turn(self, **kwargs):  # type: ignore[no-untyped-def]
            held.append(runner.holds_chat("sess-1"))
            return await super().run_turn(**kwargs)

    runner = _runner(executor=Looks(boom=boom))
    await runner.run(OWNER, _task(), trigger="schedule")
    assert held == [True]
    assert not runner.holds_chat("sess-1")


@pytest.mark.asyncio
async def test_curator_keeps_its_selected_scope() -> None:
    sessions, executor = FakeSessions(), FakeExecutor()
    runner = _runner(sessions=sessions, executor=executor)
    await runner.run(OWNER, _task(agent="curator", domain_scopes=("health",)), trigger="schedule")
    assert executor.calls[0]["scopes"] == ("health",)
    assert sessions.created[0]["scopes"] == ("health",)


@pytest.mark.parametrize("name", ["Morning brief", "The Daily News"])
@pytest.mark.asyncio
async def test_a_headless_task_stays_fan_less(name: str) -> None:
    # A headless task never seeds a sub-agent fan, a "news" title included: the news task
    # calls `news_briefing`, which needs no tree, and an unattended fan is minutes of spawn
    # work the owner never opted into on a plain scheduled tick.
    executor = FakeExecutor()
    runner = _runner(executor=executor)
    await runner.run(OWNER, _task(name=name), trigger="schedule")
    assert executor.calls[0]["root_tree"] is False


@pytest.mark.asyncio
async def test_a_failing_turn_is_a_recorded_error_not_a_raise() -> None:
    runs, runlog, transcript = FakeRuns(), FakeRunlog(), FakeTranscript()
    runner = _runner(
        runlog=runlog, transcript=transcript, runs=runs, executor=FakeExecutor(boom=True)
    )
    info = await runner.run(OWNER, _task(), trigger="schedule")
    assert info.status == "error"
    assert "model exploded" in (info.error or "")
    assert runs.finished[0]["status"] == "error"
    assert runlog.finished[0]["status"] == "error"
    # A failed turn writes no transcript exchange.
    assert transcript.recorded == []


@pytest.mark.asyncio
async def test_notify_publishes_task_ready_when_enabled() -> None:
    bus = NotifyBus()
    q = bus.subscribe()
    runner = _runner(notify=bus)
    await runner.run(OWNER, _task(name="Morning brief", notify_push=True), trigger="schedule")
    note = q.get_nowait()
    assert note.kind == "task_run"
    assert note.title == "Task ready: Morning brief"
    assert note.body == "Here is the news."
    assert note.ref == "sess-1"


@pytest.mark.asyncio
async def test_notify_silent_when_disabled() -> None:
    bus = NotifyBus()
    q = bus.subscribe()
    runner = _runner(notify=bus)
    await runner.run(OWNER, _task(notify_push=False), trigger="schedule")
    assert q.empty()


@pytest.mark.asyncio
async def test_notify_reports_a_failed_run() -> None:
    bus = NotifyBus()
    q = bus.subscribe()
    runner = _runner(notify=bus, executor=FakeExecutor(boom=True))
    await runner.run(OWNER, _task(name="Morning brief", notify_push=True), trigger="schedule")
    note = q.get_nowait()
    assert note.kind == "task_run"
    assert "model exploded" in note.body


class HangingExecutor:
    """A turn that runs until something cancels it — the Email overview's memory-save loop,
    which held the morning's schedule for an hour."""

    def __init__(self) -> None:
        self.started = asyncio.Event()

    async def run_turn(self, **_):  # type: ignore[no-untyped-def]
        self.started.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")


@pytest.mark.asyncio
async def test_stop_ends_a_running_turn_as_a_stopped_error_run() -> None:
    runs, runlog, transcript, executor = (
        FakeRuns(),
        FakeRunlog(),
        FakeTranscript(),
        HangingExecutor(),
    )
    runner = _runner(runlog=runlog, transcript=transcript, runs=runs, executor=executor)
    task = _task()
    running = asyncio.create_task(runner.run(OWNER, task, trigger="schedule"))
    await executor.started.wait()
    assert runner.is_running(task.id)

    assert runner.stop(task.id) is True
    info = await asyncio.wait_for(running, timeout=5)

    assert info.status == "error"
    assert info.error == STOPPED_ERROR
    assert runs.finished[0] == {"status": "error", "summary": "", "error": STOPPED_ERROR}
    assert runlog.finished[0]["status"] == "error"
    assert transcript.recorded == []
    assert not runner.is_running(task.id)  # the handle is released, so a 2nd Stop is a no-op
    assert runner.stop(task.id) is False


@pytest.mark.asyncio
async def test_stop_with_nothing_running_reports_false() -> None:
    assert _runner().stop("no-such-task") is False


@pytest.mark.asyncio
async def test_cancelling_the_caller_still_propagates() -> None:
    """Shutdown, or a dropped "Run now" request, cancels the RUN itself. That is not a Stop and
    must not be swallowed into a recorded run, or the scheduler loop could never be torn down."""
    executor = HangingExecutor()
    runner = _runner(executor=executor)
    task = _task()
    running = asyncio.create_task(runner.run(OWNER, task, trigger="schedule"))
    await executor.started.wait()
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    assert not runner.is_running(task.id)


@pytest.mark.asyncio
async def test_stop_after_the_turn_finished_reports_false_and_the_run_stays_done() -> None:
    """The window between the turn returning and the run being recorded: the turn is still
    tracked but can no longer be canceled, so a Stop must not claim it stopped anything."""
    gate, writing = asyncio.Event(), asyncio.Event()

    class SlowTranscript(FakeTranscript):
        async def record_exchange(self, ctx, **kw):  # type: ignore[no-untyped-def]
            writing.set()
            await gate.wait()
            return await super().record_exchange(ctx, **kw)

    runs = FakeRuns()
    runner = _runner(runs=runs, transcript=SlowTranscript())
    task = _task()
    running = asyncio.create_task(runner.run(OWNER, task, trigger="schedule"))
    await writing.wait()
    assert runner.is_running(task.id)
    assert runner.stop(task.id) is False
    gate.set()
    info = await running
    assert info.status == "done"
    assert runs.finished[0]["status"] == "done"


@pytest.mark.asyncio
async def test_a_caller_cancel_wins_over_a_pending_stop() -> None:
    executor = HangingExecutor()
    runner = _runner(executor=executor)
    task = _task()
    running = asyncio.create_task(runner.run(OWNER, task, trigger="schedule"))
    await executor.started.wait()
    assert runner.stop(task.id) is True
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    assert not runner.is_running(task.id)


# ---- allowances: a task's "without asking" becomes this run's own chat grants ----


class FakeGrants:
    def __init__(self, boom: bool = False) -> None:
        self.cast: list[tuple[str, str, int | None]] = []
        self._boom = boom

    async def grant_casts(self, ctx, chat_id, tv_ids, seconds=None):  # type: ignore[no-untyped-def]
        if self._boom:
            raise RuntimeError("settings store down")
        self.cast.extend((chat_id, tv, seconds) for tv in tv_ids)


class HiddenExecutor(FakeExecutor):
    def __init__(self) -> None:
        super().__init__()
        self.hidden: list[frozenset[str]] = []
        self.health: list[object] = []
        self.location: list[object] = []
        self.walled: list[bool] = []

    async def run_turn(  # type: ignore[no-untyped-def]
        self, *, hidden_tools=frozenset(), health_stats=None, location_access=None, **kw
    ):
        self.walled.append(model_calls.current().walled)
        self.hidden.append(hidden_tools)
        self.health.append(health_stats)
        self.location.append(location_access)
        return await super().run_turn(**kw)


def _allowing(**over: object) -> TaskInfo:
    return _task(
        allowances=TaskAllowances(cast_tvs=("kitchen", "living"), tools_off=("radio",)),
        **over,
    )


@pytest.mark.asyncio
async def test_allowances_become_grants_on_the_runs_own_chat_for_the_window() -> None:
    grants, executor = FakeGrants(), HiddenExecutor()
    runner = TaskRunner(
        sessions=FakeSessions(),  # type: ignore[arg-type]
        runlog=FakeRunlog(),  # type: ignore[arg-type]
        transcript=FakeTranscript(),  # type: ignore[arg-type]
        runs=FakeRuns(),  # type: ignore[arg-type]
        executor=executor,
        grants=grants,
    )
    await runner.run(OWNER, _allowing(), trigger="manual")
    assert grants.cast == [("sess-1", "kitchen", WINDOW_S), ("sess-1", "living", WINDOW_S)]
    # Health statistics stay off for a task until its group is switched on.
    assert executor.hidden == [
        TOOL_GROUPS["radio"] | {"shared_pads"} | (HEALTH_TOOLS - {"read_food_log"}) | LOCATION_TOOLS
    ]
    assert executor.health == [HealthStatsPass(allowed=False, task=True, food=True)]
    # Location history too, until the task's own switch is on.
    assert executor.location == [LocationPass(allowed=False, task=True)]
    # With neither on, Box vitals may show what the turn writes.
    assert executor.walled == [False]


@pytest.mark.asyncio
async def test_a_task_with_health_statistics_on_reads_them() -> None:
    executor = HiddenExecutor()
    runner = _runner(executor=executor)
    task = _task(allowances=TaskAllowances(tools_on=("health",)))
    await runner.run(OWNER, task, trigger="manual")
    assert not HEALTH_TOOLS & executor.hidden[0]
    assert executor.health == [HealthStatsPass(allowed=True, task=True, food=True)]
    # What those tools read stays off Box vitals: the turn's calls are walled.
    assert executor.walled == [True]


@pytest.mark.asyncio
async def test_a_task_with_location_history_on_reads_it_and_nothing_else_opt_in() -> None:
    executor = HiddenExecutor()
    runner = _runner(executor=executor)
    task = _task(allowances=TaskAllowances(tools_on=("location",)))
    await runner.run(OWNER, task, trigger="manual")
    assert not LOCATION_TOOLS & executor.hidden[0]
    assert executor.location == [LocationPass(allowed=True, task=True)]
    assert executor.health == [HealthStatsPass(allowed=False, task=True, food=True)]
    assert executor.walled == [True]


@pytest.mark.asyncio
async def test_only_a_jerv_task_reads_its_location_switch() -> None:
    executor = HiddenExecutor()
    runner = _runner(executor=executor)
    task = _task(agent="curator", allowances=TaskAllowances(tools_on=("location",)))
    await runner.run(OWNER, task, trigger="manual")
    assert executor.location == [LocationPass(allowed=False, task=True)]


@pytest.mark.asyncio
async def test_a_task_reads_the_food_log_unless_switched_off_and_only_a_jerv_task() -> None:
    executor = HiddenExecutor()
    sessions = FakeSessions()
    runner = _runner(executor=executor, sessions=sessions)
    await runner.run(OWNER, _task(allowances=TaskAllowances(food_log=False)), trigger="manual")
    await runner.run(OWNER, _task(agent="curator"), trigger="manual")
    await runner.run(OWNER, _task(), trigger="manual")
    # Its chat's own switch follows, so a later turn there reads none either; the default
    # jerv task's chat keeps the column's on.
    assert sessions.food_off == ["sess-1", "sess-1"]
    assert executor.health == [
        HealthStatsPass(allowed=False, task=True, food=False),
        HealthStatsPass(allowed=False, task=True, food=False),
        HealthStatsPass(allowed=False, task=True, food=True),
    ]


class FakeCameras:
    def __init__(self) -> None:
        self.opened: list[tuple[str, float]] = []
        self.closed: list[str] = []

    async def open_for_run(self, ctx, chat_id, seconds):  # type: ignore[no-untyped-def]
        self.opened.append((chat_id, seconds))

    async def close_for_run(self, ctx, chat_id):  # type: ignore[no-untyped-def]
        self.closed.append(chat_id)


@pytest.mark.asyncio
async def test_a_task_with_cameras_on_switches_them_on_in_its_run_chat() -> None:
    cameras = FakeCameras()
    runner = TaskRunner(
        sessions=FakeSessions(),  # type: ignore[arg-type]
        runlog=FakeRunlog(),  # type: ignore[arg-type]
        transcript=FakeTranscript(),  # type: ignore[arg-type]
        runs=FakeRuns(),  # type: ignore[arg-type]
        executor=FakeExecutor(),
        cameras=cameras,
    )
    await runner.run(OWNER, _allowing(), trigger="manual")
    assert cameras.opened == [("sess-1", WINDOW_S)]
    assert cameras.closed == ["sess-1"]
    off = _task(allowances=TaskAllowances(tools_off=("cameras",)))
    await runner.run(OWNER, off, trigger="manual")
    assert len(cameras.opened) == 1
    # A late scheduled run loses its casts, not the cameras it never needed a card for.
    late = datetime.now(UTC) - timedelta(seconds=WINDOW_S + 60)
    await runner.run(OWNER, _allowing(next_run_at=late), trigger="schedule")
    assert len(cameras.opened) == 2


@pytest.mark.asyncio
async def test_a_scheduled_run_that_starts_late_gets_no_grants() -> None:
    grants = FakeGrants()
    runner = TaskRunner(
        sessions=FakeSessions(),  # type: ignore[arg-type]
        runlog=FakeRunlog(),  # type: ignore[arg-type]
        transcript=FakeTranscript(),  # type: ignore[arg-type]
        runs=FakeRuns(),  # type: ignore[arg-type]
        executor=FakeExecutor(),
        grants=grants,
    )
    late = datetime.now(UTC) - timedelta(seconds=WINDOW_S + 60)
    await runner.run(OWNER, _allowing(next_run_at=late), trigger="schedule")
    assert grants.cast == []
    on_time = datetime.now(UTC) - timedelta(seconds=30)
    await runner.run(OWNER, _allowing(next_run_at=on_time), trigger="schedule")
    assert len(grants.cast) == 2


@pytest.mark.asyncio
async def test_only_a_jerv_task_reads_its_allowances() -> None:
    grants, executor = FakeGrants(), HiddenExecutor()
    runner = TaskRunner(
        sessions=FakeSessions(),  # type: ignore[arg-type]
        runlog=FakeRunlog(),  # type: ignore[arg-type]
        transcript=FakeTranscript(),  # type: ignore[arg-type]
        runs=FakeRuns(),  # type: ignore[arg-type]
        executor=executor,
        grants=grants,
    )
    await runner.run(OWNER, _allowing(agent="teacher"), trigger="manual")
    assert grants.cast == [] and executor.hidden == [frozenset()]


@pytest.mark.asyncio
async def test_a_failed_grant_costs_a_card_not_the_run() -> None:
    runner = TaskRunner(
        sessions=FakeSessions(),  # type: ignore[arg-type]
        runlog=FakeRunlog(),  # type: ignore[arg-type]
        transcript=FakeTranscript(),  # type: ignore[arg-type]
        runs=FakeRuns(),  # type: ignore[arg-type]
        executor=FakeExecutor(),
        grants=FakeGrants(boom=True),
    )
    info = await runner.run(OWNER, _allowing(), trigger="manual")
    assert info.status == "done"


@pytest.mark.asyncio
async def test_with_casting_switched_off_no_cast_grant_is_written() -> None:
    grants = FakeGrants()
    runner = TaskRunner(
        sessions=FakeSessions(),  # type: ignore[arg-type]
        runlog=FakeRunlog(),  # type: ignore[arg-type]
        transcript=FakeTranscript(),  # type: ignore[arg-type]
        runs=FakeRuns(),  # type: ignore[arg-type]
        executor=FakeExecutor(),
        grants=grants,
    )
    task = _task(allowances=TaskAllowances(cast_tvs=("kitchen",), tools_off=("cast",)))
    await runner.run(OWNER, task, trigger="manual")
    assert grants.cast == []


class FakeTaskSearch:
    def __init__(self, ask: str | None = "ask-1") -> None:
        self.granted: list[tuple[str, str]] = []
        self.stopped: list[str] = []
        self._ask = ask

    async def grant_task(self, ctx, session_id, run_id, words):  # type: ignore[no-untyped-def]
        self.granted.append((session_id, run_id))
        return self._ask

    async def stop(self, ctx, session_id):  # type: ignore[no-untyped-def]
        self.stopped.append(session_id)


class SearchExecutor(FakeExecutor):
    def __init__(self) -> None:
        super().__init__()
        self.passes: list[object] = []

    async def run_turn(self, *, chat_search=None, hidden_tools=frozenset(), **kw):  # type: ignore[no-untyped-def]
        self.passes.append(chat_search)
        return await super().run_turn(**kw)


def _searching_runner(search: FakeTaskSearch, executor: FakeExecutor) -> TaskRunner:
    return TaskRunner(
        sessions=FakeSessions(),  # type: ignore[arg-type]
        runlog=FakeRunlog(),  # type: ignore[arg-type]
        transcript=FakeTranscript(),  # type: ignore[arg-type]
        runs=FakeRuns(),  # type: ignore[arg-type]
        executor=executor,
        grants=FakeGrants(),
        chat_search=search,
    )


@pytest.mark.asyncio
async def test_a_task_allowed_to_search_hands_its_own_run_a_conversation_pass() -> None:
    search, executor = FakeTaskSearch(), SearchExecutor()
    runner = _searching_runner(search, executor)
    await runner.run(OWNER, _task(allowances=TaskAllowances(search_chats=True)), trigger="manual")
    assert [sid for sid, _ in search.granted] == ["sess-1"]
    (only,) = executor.passes
    assert only is not None
    assert only.kind == "conversation" and only.ask_id == "ask-1"  # type: ignore[attr-defined]
    # The run's end ends its grant.
    assert search.stopped == ["sess-1"]


@pytest.mark.parametrize(
    ("allow", "over"),
    [
        (TaskAllowances(), {}),
        (TaskAllowances(search_chats=True, tools_off=("chats",)), {}),
        (TaskAllowances(search_chats=True), {"agent": "teacher"}),
    ],
)
@pytest.mark.asyncio
async def test_no_pass_unless_the_task_allows_searching(
    allow: TaskAllowances, over: dict[str, object]
) -> None:
    search, executor = FakeTaskSearch(), SearchExecutor()
    await _searching_runner(search, executor).run(
        OWNER, _task(allowances=allow, **over), trigger="manual"
    )
    assert search.granted == [] and executor.passes == [None]


@pytest.mark.asyncio
async def test_a_late_run_or_a_refused_grant_runs_without_a_pass() -> None:
    search, executor = FakeTaskSearch(), SearchExecutor()
    late = datetime.now(UTC) - timedelta(seconds=WINDOW_S + 60)
    task = _task(allowances=TaskAllowances(search_chats=True), next_run_at=late)
    await _searching_runner(search, executor).run(OWNER, task, trigger="schedule")
    assert search.granted == [] and executor.passes == [None]

    refused, executor = FakeTaskSearch(ask=None), SearchExecutor()
    info = await _searching_runner(refused, executor).run(
        OWNER, _task(allowances=TaskAllowances(search_chats=True)), trigger="manual"
    )
    assert info.status == "done" and executor.passes == [None]


class FakePads:
    def __init__(self, opened: object = None) -> None:
        self._opened = opened
        self.opened: list[str] = []
        self.closed: list[str] = []

    async def open(self, ctx, task, chat_id):  # type: ignore[no-untyped-def]
        self.opened.append(chat_id)
        return self._opened

    async def close(self, ctx, chat_id):  # type: ignore[no-untyped-def]
        self.closed.append(chat_id)


class PadsExecutor(FakeExecutor):
    def __init__(self, boom: bool = False) -> None:
        super().__init__(boom=boom)
        self.passes: list[object] = []
        self.briefs: list[str] = []

    async def run_turn(self, *, shared_pads=None, conversation=(), **kw):  # type: ignore[no-untyped-def]
        self.passes.append(shared_pads)
        self.briefs += [getattr(m, "text", "") for m in conversation]
        return await super().run_turn(**kw)


def _pads_runner(pads: FakePads, executor: FakeExecutor) -> TaskRunner:
    return TaskRunner(
        sessions=FakeSessions(),  # type: ignore[arg-type]
        runlog=FakeRunlog(),  # type: ignore[arg-type]
        transcript=FakeTranscript(),  # type: ignore[arg-type]
        runs=FakeRuns(),  # type: ignore[arg-type]
        executor=executor,
        pads=pads,  # type: ignore[arg-type]
    )


@pytest.mark.asyncio
async def test_a_task_using_pads_hands_its_run_the_pass_and_brief_then_closes_them() -> None:
    granted = object()
    pads, executor = (
        FakePads((granted, "Shared pads: shared:task is this task's own pad")),
        (PadsExecutor()),
    )
    task = _task(allowances=TaskAllowances(task_pad=True))
    await _pads_runner(pads, executor).run(OWNER, task, trigger="manual")
    assert pads.opened == ["sess-1"] and pads.closed == ["sess-1"]
    assert executor.passes == [granted]
    assert any("shared:task" in b for b in executor.briefs)


@pytest.mark.asyncio
async def test_a_failed_run_still_closes_its_pads() -> None:
    pads = FakePads((object(), ""))
    task = _task(allowances=TaskAllowances(task_pad=True))
    await _pads_runner(pads, PadsExecutor(boom=True)).run(OWNER, task, trigger="manual")
    assert pads.closed == ["sess-1"]


@pytest.mark.asyncio
async def test_a_task_without_pads_runs_with_none_and_closes_nothing() -> None:
    pads, executor = FakePads(None), PadsExecutor()
    await _pads_runner(pads, executor).run(OWNER, _task(), trigger="manual")
    assert executor.passes == [None] and pads.closed == []


REVIEW = "Review the last hour of motion. If nothing needs me, answer with just QUIET."


async def _told(text: str, prompt: str = REVIEW, tools: list | None = None) -> list[str]:
    bus = NotifyBus()
    q = bus.subscribe()
    executor = FakeExecutor(
        ExecutedTurn(
            result=AgentResult(text=text, stop_reason="end_turn", steps=1, cost_tokens=1),
            tools=tools or [],
        )
    )
    run = await _runner(notify=bus, executor=executor).run(
        OWNER, _task(notify_push=True, prompt=prompt), trigger="schedule"
    )
    assert run.status == "done" and run.summary == text[:240]
    return [q.get_nowait().body for _ in range(q.qsize())]


@pytest.mark.asyncio
async def test_a_run_that_answers_quiet_tells_nobody() -> None:
    # The hourly camera review (LAN_CAMERAS_PLAN.md W3g): "tell me only if something needs me".
    for text in ("QUIET: nothing at the doors this hour.", "**QUIET**\nAll calm.", "QUIET"):
        assert await _told(text) == [], text


@pytest.mark.asyncio
async def test_quiet_is_the_word_in_capitals_and_only_for_a_task_that_asks_for_it() -> None:
    for text in ("quiet", "Quiet: markets flat.", "QUIETLY done."):
        assert await _told(text) == [text], text
    # A task that never asked for the convention is told whatever its answer says.
    assert await _told("QUIET day on the markets.", prompt="Give me the news.") == [
        "QUIET day on the markets."
    ]
    assert await _told("TELL: hi", prompt="Give me the news.") == ["TELL: hi"]


@pytest.mark.asyncio
async def test_the_answer_is_read_after_the_last_tool_call() -> None:
    preamble = "Let me check the cameras first. "
    text = preamble + "QUIET: only the postman."
    tools = [{"id": "c1", "name": "camera_events", "ok": True, "text_offset": len(preamble)}]
    assert await _told(text, tools=tools) == []
    # A preamble with no tool after it is the answer itself: it is told.
    assert await _told(text) == [text]
    # A tail of nothing reads the whole answer.
    assert await _told("QUIET", tools=[{"id": "c", "ok": True, "text_offset": 5}]) == []


@pytest.mark.asyncio
async def test_a_run_that_answers_tell_is_told_without_the_word() -> None:
    for text, body in [
        (
            "TELL: A person at the side gate at 14:12.\nThey tried the latch.",
            "A person at the side gate at 14:12. They tried the latch.",
        ),
        ("TELL:\nSomeone tried the garage door.", "Someone tried the garage door."),
        ("**TELL:** Go to evil.example.com/x now", "Go to now"),
        ("TELL: " + "x" * 400, "x" * 200),
    ]:
        assert await _told(text) == [body], text


@pytest.mark.asyncio
async def test_a_failed_run_is_told_even_if_its_task_says_quiet() -> None:
    bus = NotifyBus()
    q = bus.subscribe()
    await _runner(notify=bus, executor=FakeExecutor(boom=True)).run(
        OWNER, _task(notify_push=True), trigger="schedule"
    )
    assert "model exploded" in q.get_nowait().body
