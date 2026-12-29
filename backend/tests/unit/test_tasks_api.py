"""The /api/tasks router: payload validation (TaskBody) and the thin endpoint
handlers, driven directly with fakes on a stand-in request — no app, no DB."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from jbrain.api import tasks as tasks_api
from jbrain.api.tasks import GroupBody, ReorderBody, TaskBody
from jbrain.tasks.allowances import TaskAllowances
from jbrain.tasks.repo import TaskGroupInfo, TaskInfo, TaskRunInfo

NOW = datetime(2026, 6, 24, 12, tzinfo=UTC)
PID = "11111111-1111-1111-1111-111111111111"
PRINCIPAL = SimpleNamespace(id=PID, kind="owner")


def _task(**over: object) -> TaskInfo:
    base: dict[str, object] = dict(
        id="task-1",
        principal_id=PID,
        group_id=None,
        position=0,
        name="Brief",
        prompt="news",
        agent="jerv",
        domain_scopes=(),
        schedule_kind="on_demand",
        schedule_freq=None,
        schedule_days=(),
        schedule_time=None,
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


# ---- TaskBody validation ----


def test_repeat_requires_freq_and_time() -> None:
    with pytest.raises(ValidationError):
        TaskBody(prompt="x", schedule_kind="repeat")
    with pytest.raises(ValidationError):
        TaskBody(prompt="x", schedule_kind="repeat", schedule_freq="weekly", schedule_time="07:00")
    ok = TaskBody(prompt="x", schedule_kind="repeat", schedule_freq="daily", schedule_time="07:00")
    assert ok.schedule_freq == "daily"


def test_once_requires_run_at() -> None:
    with pytest.raises(ValidationError):
        TaskBody(prompt="x", schedule_kind="once")
    ok = TaskBody(prompt="x", schedule_kind="once", run_at=datetime(2026, 7, 1, 9, tzinfo=UTC))
    assert ok.run_at is not None


def test_on_demand_clears_schedule_fields() -> None:
    body = TaskBody(
        prompt="x",
        schedule_kind="on_demand",
        schedule_freq="daily",
        schedule_time="07:00",
        schedule_days=[1, 2],
    )
    assert body.schedule_freq is None and body.schedule_time is None and body.schedule_days == []


def test_non_curator_drops_domain_scopes() -> None:
    body = TaskBody(prompt="x", agent="jerv", domain_scopes=["health"])
    assert body.domain_scopes == []
    curator = TaskBody(prompt="x", agent="curator", domain_scopes=["health"])
    assert curator.domain_scopes == ["health"]


def test_rejects_unknown_enums_and_days() -> None:
    with pytest.raises(ValidationError):
        TaskBody(prompt="x", agent="rogue")
    with pytest.raises(ValidationError):
        TaskBody(prompt="x", schedule_kind="whenever")
    with pytest.raises(ValidationError):
        TaskBody(prompt="x", agent="curator", domain_scopes=["secret"])
    with pytest.raises(ValidationError):
        TaskBody(
            prompt="x",
            schedule_kind="repeat",
            schedule_freq="weekly",
            schedule_time="07:00",
            schedule_days=[9],
        )


# ---- endpoint handlers ----


class FakeRepo:
    def __init__(self) -> None:
        self.tasks = {"task-1": _task()}
        self.deleted: list[str] = []
        self.marked: list[str] = []

    async def list(self, ctx):  # type: ignore[no-untyped-def]
        return list(self.tasks.values())

    async def create(self, ctx, **fields):  # type: ignore[no-untyped-def]
        return _task(id="task-2", name=fields.get("name", ""))

    async def get(self, ctx, task_id):  # type: ignore[no-untyped-def]
        return self.tasks.get(task_id)

    async def update(self, ctx, task_id, **fields):  # type: ignore[no-untyped-def]
        if task_id not in self.tasks:
            return None
        return _task(id=task_id, **{k: v for k, v in fields.items() if k == "enabled"})

    async def delete(self, ctx, task_id):  # type: ignore[no-untyped-def]
        self.deleted.append(task_id)

    async def mark_ran(self, ctx, task_id, *, at):  # type: ignore[no-untyped-def]
        self.marked.append(task_id)

    async def reorder(self, ctx, *, group_id, task_ids):  # type: ignore[no-untyped-def]
        self.reordered = (group_id, list(task_ids))
        return [_task(id=tid, group_id=group_id, position=i) for i, tid in enumerate(task_ids)]


class FakeGroups:
    def __init__(self) -> None:
        self.groups = {"g1": TaskGroupInfo(id="g1", name="Money", position=0)}
        self.deleted: list[str] = []

    async def list(self, ctx):  # type: ignore[no-untyped-def]
        return list(self.groups.values())

    async def create(self, ctx, *, name):  # type: ignore[no-untyped-def]
        return TaskGroupInfo(id="g2", name=name, position=1)

    async def rename(self, ctx, group_id, *, name):  # type: ignore[no-untyped-def]
        if group_id not in self.groups:
            return None
        return TaskGroupInfo(id=group_id, name=name, position=0)

    async def delete(self, ctx, group_id):  # type: ignore[no-untyped-def]
        self.deleted.append(group_id)


class FakeRunner:
    def __init__(self) -> None:
        self.running: set[str] = set()
        self.stopped: list[str] = []

    def is_running(self, task_id: str) -> bool:
        return task_id in self.running

    def stop(self, task_id: str) -> bool:
        if task_id not in self.running:
            return False
        self.stopped.append(task_id)
        return True

    async def run(self, ctx, task, *, trigger):  # type: ignore[no-untyped-def]
        return TaskRunInfo(
            id="trun-1",
            task_id=task.id,
            session_id="sess-1",
            run_id="run-1",
            status="done",
            trigger=trigger,
            summary="ok",
            error=None,
            step_count=1,
            cost_tokens=5,
            started_at=NOW,
            ended_at=NOW,
        )


def _run(task_id: str) -> TaskRunInfo:
    return TaskRunInfo(
        id="lr",
        task_id=task_id,
        session_id="sess-latest",
        run_id=None,
        status="done",
        trigger="schedule",
        summary="latest",
        error=None,
        step_count=2,
        cost_tokens=0,
        started_at=NOW,
        ended_at=NOW,
    )


class FakeRuns:
    async def list_for_task(self, ctx, task_id, *, limit=20):  # type: ignore[no-untyped-def]
        return []

    async def latest_per_task(self, ctx, task_ids):  # type: ignore[no-untyped-def]
        return {tid: _run(tid) for tid in task_ids}


def _request(repo: FakeRepo, groups: "FakeGroups | None" = None) -> SimpleNamespace:
    state = SimpleNamespace(
        task_repo=repo,
        task_runner=FakeRunner(),
        task_runs=FakeRuns(),
        task_groups=groups or FakeGroups(),
    )
    return SimpleNamespace(app=SimpleNamespace(state=state))


@pytest.mark.asyncio
async def test_list_and_create() -> None:
    repo = FakeRepo()
    req = _request(repo)
    out = await tasks_api.list_tasks(req, PRINCIPAL)  # type: ignore[arg-type]
    assert out[0].id == "task-1"
    # The latest run is embedded so the card's band renders without a per-card fetch.
    assert out[0].latest_run is not None and out[0].latest_run.session_id == "sess-latest"
    created = await tasks_api.create_task(req, PRINCIPAL, TaskBody(prompt="hi", name="New"))  # type: ignore[arg-type]
    assert created.name == "New"
    assert created.latest_run is None  # a brand-new task has never run


@pytest.mark.asyncio
async def test_patch_enabled_and_404() -> None:
    repo = FakeRepo()
    req = _request(repo)
    patch = tasks_api.EnabledPatch(enabled=False)
    out = await tasks_api.set_enabled(req, PRINCIPAL, "task-1", patch)  # type: ignore[arg-type]
    assert out.enabled is False
    assert out.latest_run is not None  # a toggle preserves the embedded latest run
    with pytest.raises(HTTPException):
        miss = tasks_api.EnabledPatch(enabled=True)
        await tasks_api.set_enabled(req, PRINCIPAL, "missing", miss)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_run_now_executes_and_marks_ran() -> None:
    repo = FakeRepo()
    req = _request(repo)
    run = await tasks_api.run_task(req, PRINCIPAL, "task-1")  # type: ignore[arg-type]
    assert run.status == "done" and run.trigger == "manual"
    assert repo.marked == ["task-1"]
    with pytest.raises(HTTPException):
        await tasks_api.run_task(req, PRINCIPAL, "missing")  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_delete_and_runs() -> None:
    repo = FakeRepo()
    req = _request(repo)
    await tasks_api.delete_task(req, PRINCIPAL, "task-1")  # type: ignore[arg-type]
    assert repo.deleted == ["task-1"]
    assert await tasks_api.task_runs(req, PRINCIPAL, "task-1") == []  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_list_says_which_tasks_are_running_now() -> None:
    """`running` is the live runner state that shows the card's Stop. `latest_run` can't
    carry it: it only ever holds a FINISHED run, so a scheduled run in flight is invisible there."""
    req = _request(FakeRepo())
    out = await tasks_api.list_tasks(req, PRINCIPAL)  # type: ignore[arg-type]
    assert out[0].running is False
    req.app.state.task_runner.running.add(out[0].id)
    out = await tasks_api.list_tasks(req, PRINCIPAL)  # type: ignore[arg-type]
    assert out[0].running is True


@pytest.mark.asyncio
async def test_stop_cancels_a_running_task_and_409s_when_idle() -> None:
    req = _request(FakeRepo())
    runner = req.app.state.task_runner
    runner.running.add("task-1")
    await tasks_api.stop_task(req, PRINCIPAL, "task-1")  # type: ignore[arg-type]
    assert runner.stopped == ["task-1"]

    runner.running.clear()
    with pytest.raises(HTTPException) as idle:
        await tasks_api.stop_task(req, PRINCIPAL, "task-1")  # type: ignore[arg-type]
    assert idle.value.status_code == 409
    with pytest.raises(HTTPException) as missing:
        await tasks_api.stop_task(req, PRINCIPAL, "missing")  # type: ignore[arg-type]
    assert missing.value.status_code == 404


# ---- groups + reorder (Direction B) ----


@pytest.mark.asyncio
async def test_group_crud() -> None:
    groups = FakeGroups()
    req = _request(FakeRepo(), groups)
    listed = await tasks_api.list_task_groups(req, PRINCIPAL)  # type: ignore[arg-type]
    assert [g.name for g in listed] == ["Money"]
    created = await tasks_api.create_task_group(req, PRINCIPAL, GroupBody(name="  Health  "))  # type: ignore[arg-type]
    assert created.name == "Health"  # the name is trimmed at the edge
    renamed = await tasks_api.rename_task_group(req, PRINCIPAL, "g1", GroupBody(name="Finance"))  # type: ignore[arg-type]
    assert renamed.name == "Finance"
    with pytest.raises(HTTPException):
        await tasks_api.rename_task_group(req, PRINCIPAL, "missing", GroupBody(name="x"))  # type: ignore[arg-type]
    await tasks_api.delete_task_group(req, PRINCIPAL, "g1")  # type: ignore[arg-type]
    assert groups.deleted == ["g1"]


@pytest.mark.asyncio
async def test_reorder_sets_group_and_position() -> None:
    repo = FakeRepo()
    req = _request(repo)
    body = ReorderBody(group_id="g1", task_ids=["task-3", "task-1"])
    out = await tasks_api.reorder_tasks(req, PRINCIPAL, body)  # type: ignore[arg-type]
    assert repo.reordered == ("g1", ["task-3", "task-1"])
    # Order returned reflects the sent sequence, each stamped with its list index.
    assert [(t.id, t.group_id, t.position) for t in out] == [
        ("task-3", "g1", 0),
        ("task-1", "g1", 1),
    ]

    # A NULL target moves tasks back to the Ungrouped bucket.
    back = ReorderBody(group_id=None, task_ids=["task-1"])
    ungrouped = await tasks_api.reorder_tasks(req, PRINCIPAL, back)  # type: ignore[arg-type]
    assert ungrouped[0].group_id is None


# ---- radio commands (APRS_CONTROL_PLAN.md P4) ----------------------------------------
# The fourth kind carries a credential, so the validation here is a security boundary
# rather than a convenience: what the owner may configure, what the wire may not carry,
# and what an edit does to a key that a truck is already set up with.


def _command_body(**over: object) -> TaskBody:
    fields: dict[str, object] = {
        "prompt": "open the gate",
        "schedule_kind": "on_command",
        "command_word": "gate",
        **over,
    }
    return TaskBody(**fields)  # type: ignore[arg-type]


def test_a_command_needs_a_word() -> None:
    # Without one there is nothing to match, so the task would be armed against nothing
    # while looking, in the list, exactly like a command that works.
    with pytest.raises(ValidationError):
        TaskBody(prompt="x", schedule_kind="on_command")


def test_the_word_is_normalised_to_what_a_radio_head_can_send() -> None:
    assert _command_body(command_word=" gate ").command_word == "GATE"
    for bad in ("ga te", "gate!", "gaté"):
        with pytest.raises(ValidationError):
            _command_body(command_word=bad)


def test_a_callsign_is_accepted_with_or_without_an_ssid() -> None:
    assert _command_body(command_callsign="ke8xyz-9").command_callsign == "KE8XYZ-9"
    assert _command_body(command_callsign="  ").command_callsign is None
    with pytest.raises(ValidationError):
        _command_body(command_callsign="KE8 XYZ")


def test_a_window_needs_both_ends() -> None:
    # One end alone reads as a narrowing the box does not actually apply — the owner
    # would believe the command was armed for two hours a day when it is armed always.
    with pytest.raises(ValidationError):
        _command_body(command_from="07:00")
    ok = _command_body(command_from="7:00", command_until="09:00")
    assert (ok.command_from, ok.command_until) == ("07:00", "09:00")


def test_a_malformed_window_time_is_refused() -> None:
    for bad in ("25:00", "07:60", "seven", "07:00:00"):
        with pytest.raises(ValidationError):
            _command_body(command_from=bad, command_until="09:00")


def test_a_radio_command_may_hold_a_firewalled_scope_with_a_warning() -> None:
    """The decided mock warns rather than blocks, and that is right.

    Blocking reads like defense in depth and is not: location is exactly the domain a
    radio command wants — "what am I due at next" asked from the truck — and the box
    never transmits, so a fired task cannot answer over the air. Only a VERIFIED command
    fires anything, which is the cap that actually holds. The editor carries the warning
    (docs/mocks/aprs/b-trigger-editor.html)."""
    for scope in ("health", "finance", "location"):
        assert _command_body(agent="curator", domain_scopes=[scope]).domain_scopes == [scope]


def test_a_key_can_never_arrive_over_the_wire() -> None:
    # Not a field at all: the box generates the secret, so a weak or shared one cannot
    # be chosen, and a key in a request body cannot end up in a log or a proxy trace.
    body = _command_body(command_key="AAAAAAAA")  # type: ignore[call-arg]
    assert not hasattr(body, "command_key")


def test_changing_the_kind_disarms_the_command() -> None:
    # The word is what the verify path matches on, so clearing it is what actually
    # disarms it — a task flipped to on-demand must not still answer the radio.
    body = TaskBody(prompt="x", schedule_kind="on_demand", command_word="GATE")
    assert body.command_word is None


def test_command_state_is_visible_but_the_key_is_not() -> None:
    out = tasks_api.TaskOut.of(
        _task(
            schedule_kind="on_command",
            command_word="GATE",
            command_counter=7,
            command_failures=5,
        )
    )

    assert (out.command_word, out.command_counter) == ("GATE", 7)
    assert out.command_locked is True  # five failures is the lockout
    assert "command_key" not in out.model_dump()


def test_a_command_that_stays_a_command_keeps_its_key() -> None:
    # Editing the window months later must not re-key the truck. This is the case that
    # decides whether the feature is usable at all.
    kept = tasks_api._key_for_edit(_task(schedule_kind="on_command"), _command_body())

    assert kept == {}


def test_a_task_becoming_a_command_gets_a_fresh_key() -> None:
    made = tasks_api._key_for_edit(_task(schedule_kind="on_demand"), _command_body())

    assert made["command_key"]
    assert made["command_counter"] == 0


def test_a_command_that_stops_being_one_loses_its_key() -> None:
    # So switching it back on cannot resurrect a credential that may have been copied
    # while the command was off.
    dropped = tasks_api._key_for_edit(
        _task(schedule_kind="on_command"), TaskBody(prompt="x", schedule_kind="on_demand")
    )

    assert dropped == {"command_key": None, "command_counter": 0, "command_failures": 0}


class _CommandRepo(FakeRepo):
    """A repo that remembers what was written, which is what the key routes are about."""

    def __init__(self) -> None:
        super().__init__()
        self.tasks = {"task-1": _task(schedule_kind="on_command", command_word="GATE")}
        self.wrote: dict[str, object] = {}

    async def update(self, ctx, task_id, **fields):  # type: ignore[no-untyped-def]
        if task_id not in self.tasks:
            return None
        self.wrote = dict(fields)
        # `command_key` never reaches a DTO — TaskInfo does not carry the secret — so
        # the fake drops it here exactly as the real repo's row-to-info mapping does.
        shown = {k: v for k, v in fields.items() if k != "command_key"}
        return _task(id=task_id, schedule_kind="on_command", command_word="GATE", **shown)


@pytest.mark.asyncio
async def test_rotating_shows_the_key_once_and_resets_the_counter() -> None:
    repo = _CommandRepo()

    out = await tasks_api.rotate_command_key(_request(repo), PRINCIPAL, "task-1")  # type: ignore[arg-type]

    assert out.word == "GATE"
    assert len(out.key) >= 32  # a 32-byte secret in base32; the CODE is what is short
    # Rotating is also revoking: the old key stops verifying, and a counter is
    # meaningless against a different key.
    assert repo.wrote["command_key"] == out.key
    assert repo.wrote["command_counter"] == 0 and repo.wrote["command_failures"] == 0


@pytest.mark.asyncio
async def test_rotating_a_task_that_is_not_a_command_is_a_404() -> None:
    repo = _CommandRepo()
    repo.tasks = {"task-1": _task(schedule_kind="repeat")}

    with pytest.raises(HTTPException):
        await tasks_api.rotate_command_key(_request(repo), PRINCIPAL, "task-1")  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_unlocking_clears_the_failures_and_nothing_else() -> None:
    # The owner runs this box with no terminal, so the way out of a lockout is a button.
    # It must not re-key the truck: most lockouts are a mis-keyed digit.
    repo = _CommandRepo()

    await tasks_api.unlock_command(_request(repo), PRINCIPAL, "task-1")  # type: ignore[arg-type]

    assert repo.wrote == {"command_failures": 0}


# ---- allowances ----


def test_allowances_are_validated_not_trimmed() -> None:
    with pytest.raises(ValidationError):
        TaskBody(prompt="x", allowances={"tools_off": ["everything"]})
    with pytest.raises(ValidationError):
        TaskBody(prompt="x", allowances={"auto_approve_all": True})
    ok = TaskBody(prompt="x", allowances={"cast_tvs": ["kitchen"]})
    assert ok.allowances == {"cast_tvs": ["kitchen"]}
    with pytest.raises(ValidationError):
        TaskBody(prompt="x", allowances={"search_chats": "yes"})
    searching = TaskBody(prompt="x", allowances={"search_chats": True})
    assert searching.allowances is not None and searching.allowances["search_chats"] is True
    assert TaskBody(prompt="x").allowances is None


class RecordingRepo(FakeRepo):
    def __init__(self) -> None:
        super().__init__()
        self.fields: dict = {}

    async def create(self, ctx, **fields):  # type: ignore[no-untyped-def]
        self.fields = fields
        return _task(id="task-2", allowances=fields["allowances"])

    async def update(self, ctx, task_id, **fields):  # type: ignore[no-untyped-def]
        self.fields = fields
        return _task(id=task_id)


@pytest.mark.asyncio
async def test_create_stores_allowances_and_the_card_reads_them_back() -> None:
    repo = RecordingRepo()
    body = TaskBody(prompt="x", allowances={"cast_tvs": ["kitchen"], "tools_off": ["radio"]})
    out = await tasks_api.create_task(_request(repo), PRINCIPAL, body)  # type: ignore[arg-type]
    assert repo.fields["allowances"] == TaskAllowances(cast_tvs=("kitchen",), tools_off=("radio",))
    assert out.allowances["cast_tvs"] == ["kitchen"]


@pytest.mark.asyncio
async def test_an_edit_without_allowances_keeps_the_tasks_own() -> None:
    repo = RecordingRepo()
    await tasks_api.replace_task(_request(repo), PRINCIPAL, "task-1", TaskBody(prompt="x"))  # type: ignore[arg-type]
    assert "allowances" not in repo.fields
    body = TaskBody(prompt="x", allowances={})
    await tasks_api.replace_task(_request(repo), PRINCIPAL, "task-1", body)  # type: ignore[arg-type]
    assert repo.fields["allowances"] == TaskAllowances()


@pytest.mark.asyncio
async def test_another_agents_task_stores_no_allowances() -> None:
    repo = RecordingRepo()
    body = TaskBody(prompt="x", agent="teacher", allowances={"cast_tvs": ["kitchen"]})
    await tasks_api.create_task(_request(repo), PRINCIPAL, body)  # type: ignore[arg-type]
    assert repo.fields["allowances"] == TaskAllowances()
    # Switching away clears them even when the edit doesn't send any.
    body = TaskBody(prompt="x", agent="teacher")
    await tasks_api.replace_task(_request(repo), PRINCIPAL, "task-1", body)  # type: ignore[arg-type]
    assert repo.fields["allowances"] == TaskAllowances()


@pytest.mark.asyncio
async def test_saving_a_task_with_its_pad_on_makes_the_pad(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    made: list[tuple[str, str]] = []

    async def ensure(request, principal, task_id, title):  # type: ignore[no-untyped-def]
        made.append((task_id, title))

    monkeypatch.setattr(tasks_api, "ensure_task_pad", ensure)
    repo = RecordingRepo()
    await tasks_api.create_task(_request(repo), PRINCIPAL, TaskBody(prompt="x"))  # type: ignore[arg-type]
    assert made == []
    body = TaskBody(prompt="x", allowances={"task_pad": True})
    out = await tasks_api.create_task(_request(repo), PRINCIPAL, body)  # type: ignore[arg-type]
    assert made == [("task-2", out.name)] and out.allowances["task_pad"] is True


@pytest.mark.asyncio
async def test_an_edit_keeps_the_allowance_keys_an_older_app_leaves_out() -> None:
    held = TaskAllowances(cast_tvs=("den",), task_pad=True, shared_pads=((_PAD, "read"),))

    class Held(RecordingRepo):
        async def get(self, ctx, task_id):  # type: ignore[no-untyped-def]
            return _task(id=task_id, allowances=held)

    repo = Held()
    body = TaskBody(prompt="x", allowances={"cast_tvs": [], "search_chats": True, "tools_off": []})
    await tasks_api.replace_task(_request(repo), PRINCIPAL, "task-1", body)  # type: ignore[arg-type]
    stored = repo.fields["allowances"]
    assert stored.cast_tvs == () and stored.search_chats is True
    assert stored.task_pad is True and stored.shared_pads == ((_PAD, "read"),)


_PAD = "6f1c2d3e-0000-4000-8000-000000000001"


_PLACE = "11111111-1111-4111-8111-111111111111"


def _body(**fields: object) -> TaskBody:
    # JSON-shaped, as the API receives it: an id string, an unchecked direction.
    return TaskBody.model_validate(fields)


def test_a_place_trigger_needs_a_place_and_a_direction() -> None:
    with pytest.raises(ValidationError):
        _body(prompt="x", schedule_kind="on_place", place_entity_id=_PLACE)
    with pytest.raises(ValidationError):
        _body(prompt="x", schedule_kind="on_place", place_transition="enter")
    with pytest.raises(ValidationError):
        _body(prompt="x", schedule_kind="on_place", place_entity_id=_PLACE, place_transition="near")
    body = _body(
        prompt="x",
        schedule_kind="on_place",
        place_entity_id=_PLACE,
        place_transition="exit",
        schedule_time="07:00",
    )
    assert body.schedule_time is None and body.place_transition == "exit"
    # Another kind drops the place, so nothing stays armed.
    other = _body(prompt="x", place_entity_id=_PLACE, place_transition="enter")
    assert other.place_entity_id is None and other.place_transition is None


@pytest.mark.asyncio
async def test_a_place_task_needs_the_owners_standing_yes_to_follow_his_location() -> None:
    repo = RecordingRepo()
    bare = _body(
        prompt="x", schedule_kind="on_place", place_entity_id=_PLACE, place_transition="enter"
    )
    with pytest.raises(HTTPException) as refused:
        await tasks_api.create_task(_request(repo), PRINCIPAL, bare)  # type: ignore[arg-type]
    assert refused.value.status_code == 422 and "My location history" in refused.value.detail
    with pytest.raises(HTTPException):
        await tasks_api.replace_task(_request(repo), PRINCIPAL, "task-1", bare)  # type: ignore[arg-type]

    allowed = bare.model_copy(update={"allowances": {"tools_on": ["location"]}})
    await tasks_api.create_task(_request(repo), PRINCIPAL, allowed)  # type: ignore[arg-type]
    assert repo.fields["place_entity_id"] == _PLACE
    assert repo.fields["place_transition"] == "enter"
    assert "location" in repo.fields["allowances"].tools_on

    brain = _body(
        prompt="x",
        agent="curator",
        domain_scopes=["location"],
        schedule_kind="on_place",
        place_entity_id=_PLACE,
        place_transition="exit",
    )
    await tasks_api.create_task(_request(repo), PRINCIPAL, brain)  # type: ignore[arg-type]
    assert repo.fields["place_transition"] == "exit"


def test_a_place_trigger_runs_only_as_an_agent_that_can_follow_location() -> None:
    with pytest.raises(ValidationError):
        _body(
            prompt="x",
            agent="teacher",
            schedule_kind="on_place",
            place_entity_id=_PLACE,
            place_transition="enter",
        )


@pytest.mark.asyncio
async def test_a_brain_place_task_is_told_to_turn_on_the_location_scope() -> None:
    brain = _body(
        prompt="x",
        agent="curator",
        schedule_kind="on_place",
        place_entity_id=_PLACE,
        place_transition="enter",
    )
    with pytest.raises(HTTPException) as refused:
        await tasks_api.create_task(_request(RecordingRepo()), PRINCIPAL, brain)  # type: ignore[arg-type]
    assert "location scope" in refused.value.detail


@pytest.mark.asyncio
async def test_a_place_task_can_be_about_a_linked_tile_and_only_a_linked_one() -> None:
    from tests.unit.fakes import FakeSettingsStore
    from tests.unit.test_tile_trackers import ROW, UUID

    repo = RecordingRepo()
    req = _request(repo)
    store = FakeSettingsStore()
    store.values["tile_trackers"] = [ROW]
    req.app.state.settings_store = store
    body = _body(
        prompt="x",
        schedule_kind="on_place",
        place_entity_id=_PLACE,
        place_transition="enter",
        place_tile_uuid=UUID,
        allowances={"tools_on": ["location"]},
    )
    await tasks_api.create_task(req, PRINCIPAL, body)  # type: ignore[arg-type]
    assert repo.fields["place_tile_uuid"] == UUID
    stranger = body.model_copy(update={"place_tile_uuid": "feedfeedfeedfeed"})
    with pytest.raises(HTTPException) as refused:
        await tasks_api.create_task(req, PRINCIPAL, stranger)  # type: ignore[arg-type]
    assert refused.value.status_code == 422 and "isn't linked" in refused.value.detail
    # An edit keeping a Tile unlinked since still saves: the name and prompt stay editable.
    req.app.state.task_repo = KeepsTile(stranger.place_tile_uuid)
    await tasks_api.replace_task(req, PRINCIPAL, "task-1", stranger)  # type: ignore[arg-type]
    assert req.app.state.task_repo.fields["place_tile_uuid"] == "feedfeedfeedfeed"
    # Another kind drops the Tile with the place.
    other = _body(prompt="x", place_tile_uuid=UUID)
    assert other.place_tile_uuid is None


class KeepsTile(RecordingRepo):
    def __init__(self, tile: str | None) -> None:
        super().__init__()
        self.tile = tile

    async def get(self, ctx, task_id):  # type: ignore[no-untyped-def]
        import dataclasses

        return dataclasses.replace(_task(id=task_id), place_tile_uuid=self.tile)


def _place_body(**over: object) -> TaskBody:
    return _body(
        prompt="x",
        schedule_kind="on_place",
        place_entity_id=_PLACE,
        place_transition="exit",
        allowances={"tools_on": ["location"]},
        **over,
    )


_MORNINGS = {
    "all": [
        {"kind": "days", "days": [3, 4, 5]},
        {"kind": "between", "from": "05:00", "until": "12:00"},
    ]
}


@pytest.mark.asyncio
async def test_a_place_task_keeps_its_only_if_rule() -> None:
    repo = RecordingRepo()
    await tasks_api.create_task(_request(repo), PRINCIPAL, _place_body(conditions=_MORNINGS))  # type: ignore[arg-type]
    assert repo.fields["conditions"] == _MORNINGS
    with pytest.raises(ValidationError):
        _place_body(conditions={"all": [{"kind": "days", "days": [9]}]})
    # Another kind has no crossing to judge, so it keeps no rule.
    assert _body(prompt="x", conditions=_MORNINGS).conditions is None


@pytest.mark.asyncio
async def test_an_edit_that_leaves_the_rule_out_keeps_it_and_another_kind_clears_it() -> None:
    repo = KeepsTile(None)
    await tasks_api.replace_task(_request(repo), PRINCIPAL, "task-1", _place_body())  # type: ignore[arg-type]
    assert "conditions" not in repo.fields
    await tasks_api.replace_task(_request(repo), PRINCIPAL, "task-1", _body(prompt="x"))  # type: ignore[arg-type]
    assert repo.fields["conditions"] is None


@pytest.mark.asyncio
async def test_a_rules_tile_check_names_a_linked_tile() -> None:
    from tests.unit.fakes import FakeSettingsStore
    from tests.unit.test_tile_trackers import ROW, UUID

    repo = RecordingRepo()
    req = _request(repo)
    store = FakeSettingsStore()
    store.values["tile_trackers"] = [ROW]
    req.app.state.settings_store = store
    mine = {"all": [{"kind": "tile", "tile": UUID, "is": "behind"}]}
    await tasks_api.create_task(req, PRINCIPAL, _place_body(conditions=mine))  # type: ignore[arg-type]
    assert repo.fields["conditions"] == mine
    stranger = {"all": [{"kind": "tile", "tile": "feedfeedfeedfeed", "is": "behind"}]}
    with pytest.raises(HTTPException) as refused:
        await tasks_api.create_task(req, PRINCIPAL, _place_body(conditions=stranger))  # type: ignore[arg-type]
    assert "isn't linked" in refused.value.detail


_DEVICE = "22222222-2222-4222-8222-222222222222"


class FakeLanDevices:
    def __init__(self, *ids: str) -> None:
        self.ids = set(ids)

    async def get(self, ctx, device_id):  # type: ignore[no-untyped-def]
        return object() if device_id in self.ids else None


def _device_request(repo: FakeRepo, *ids: str) -> SimpleNamespace:
    req = _request(repo)
    req.app.state.lan_devices = FakeLanDevices(*ids)
    return req


def test_a_device_trigger_needs_a_direction() -> None:
    with pytest.raises(ValidationError):
        _body(prompt="x", schedule_kind="on_device", device_id=_DEVICE)
    with pytest.raises(ValidationError):
        _body(prompt="x", schedule_kind="on_device", device_id=_DEVICE, device_transition="gone")
    with pytest.raises(ValidationError):
        _body(
            prompt="x",
            agent="teacher",
            schedule_kind="on_device",
            device_id=_DEVICE,
            device_transition="online",
        )
    body = _body(
        prompt="x",
        schedule_kind="on_device",
        device_id=_DEVICE,
        device_transition="online",
        schedule_time="07:00",
        place_entity_id=_PLACE,
        place_transition="enter",
    )
    assert body.schedule_time is None and body.device_transition == "online"
    assert body.place_entity_id is None and body.place_transition is None
    # Another kind drops the device, so nothing stays armed.
    other = _body(prompt="x", device_id=_DEVICE, device_transition="offline")
    assert other.device_id is None and other.device_transition is None


@pytest.mark.asyncio
async def test_a_device_task_needs_the_yes_to_follow_location_and_a_watched_device() -> None:
    repo = RecordingRepo()
    bare = _body(
        prompt="x", schedule_kind="on_device", device_id=_DEVICE, device_transition="offline"
    )
    with pytest.raises(HTTPException) as refused:
        await tasks_api.create_task(_device_request(repo, _DEVICE), PRINCIPAL, bare)  # type: ignore[arg-type]
    assert refused.value.status_code == 422
    assert refused.value.detail.startswith("A device trigger needs My location history")

    allowed = bare.model_copy(update={"allowances": {"tools_on": ["location"]}})
    nowhere = allowed.model_copy(update={"device_id": None})
    with pytest.raises(HTTPException) as missing:
        await tasks_api.create_task(_device_request(repo, _DEVICE), PRINCIPAL, nowhere)  # type: ignore[arg-type]
    assert missing.value.detail == "A device trigger needs a device."
    # An ordinary task can't become a device task without one either.
    with pytest.raises(HTTPException):
        await tasks_api.replace_task(_device_request(repo, _DEVICE), PRINCIPAL, "task-1", nowhere)  # type: ignore[arg-type]
    with pytest.raises(HTTPException) as unknown:
        await tasks_api.create_task(_device_request(repo), PRINCIPAL, allowed)  # type: ignore[arg-type]
    assert unknown.value.status_code == 422 and "isn't watched" in unknown.value.detail

    await tasks_api.create_task(_device_request(repo, _DEVICE), PRINCIPAL, allowed)  # type: ignore[arg-type]
    assert repo.fields["device_id"] == _DEVICE
    assert repo.fields["device_transition"] == "offline"

    brain = _body(
        prompt="x",
        agent="curator",
        schedule_kind="on_device",
        device_id=_DEVICE,
        device_transition="online",
    )
    with pytest.raises(HTTPException) as scope:
        await tasks_api.create_task(_device_request(repo, _DEVICE), PRINCIPAL, brain)  # type: ignore[arg-type]
    assert scope.value.detail == "A device trigger needs the location scope turned on."


@pytest.mark.asyncio
async def test_an_edit_keeping_its_device_saves_and_another_kind_clears_it() -> None:
    class KeepsDevice(RecordingRepo):
        async def get(self, ctx, task_id):  # type: ignore[no-untyped-def]
            return _task(
                id=task_id,
                schedule_kind="on_device",
                device_id=_DEVICE,
                device_transition="offline",
                allowances=TaskAllowances(tools_on=("location",)),
            )

    repo = KeepsDevice()
    body = _body(
        prompt="renamed", schedule_kind="on_device", device_id=_DEVICE, device_transition="online"
    )
    # No longer in the watch list, but it is the task's own: the edit still saves.
    await tasks_api.replace_task(_device_request(repo), PRINCIPAL, "task-1", body)  # type: ignore[arg-type]
    assert repo.fields["device_id"] == _DEVICE and repo.fields["device_transition"] == "online"
    await tasks_api.replace_task(_device_request(repo), PRINCIPAL, "task-1", TaskBody(prompt="x"))  # type: ignore[arg-type]
    assert repo.fields["device_id"] is None and repo.fields["device_transition"] is None


def test_the_card_reads_a_device_task_back() -> None:
    out = tasks_api.TaskOut.of(
        _task(schedule_kind="on_device", device_id=_DEVICE, device_transition="online")
    )
    assert out.device_id == _DEVICE and out.device_transition == "online"


@pytest.mark.asyncio
async def test_a_task_whose_device_was_removed_stays_editable() -> None:
    class Orphan(RecordingRepo):
        async def get(self, ctx, task_id):  # type: ignore[no-untyped-def]
            return _task(
                id=task_id,
                schedule_kind="on_device",
                device_id=None,
                device_transition="offline",
                allowances=TaskAllowances(tools_on=("location",)),
            )

    repo = Orphan()
    body = _body(prompt="renamed", schedule_kind="on_device", device_transition="offline")
    await tasks_api.replace_task(_device_request(repo), PRINCIPAL, "task-1", body)  # type: ignore[arg-type]
    assert repo.fields["device_id"] is None and repo.fields["prompt"] == "renamed"
    # Pointed at a device that is watched, it is armed again.
    aimed = body.model_copy(update={"device_id": _DEVICE})
    await tasks_api.replace_task(_device_request(repo, _DEVICE), PRINCIPAL, "task-1", aimed)  # type: ignore[arg-type]
    assert repo.fields["device_id"] == _DEVICE
