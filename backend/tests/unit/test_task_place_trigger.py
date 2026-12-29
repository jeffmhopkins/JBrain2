"""Tasks fired by arriving at or leaving a saved place (tasks/place_trigger.py): which crossings
run a task (fresh, not just fired, allowed to follow the owner's location), what the run is
told, and the tick that runs them. Pure: the repo, runner and device lookup are faked."""

from datetime import UTC, datetime, timedelta

import pytest

from jbrain.tasks import place_trigger, scheduler
from jbrain.tasks.allowances import LOCATION_GROUP, TaskAllowances
from jbrain.tasks.repo import Crossing, TaskInfo

NOW = datetime(2026, 12, 27, 22, 40, tzinfo=UTC)


def _task(**over: object) -> TaskInfo:
    base: dict[str, object] = dict(
        id="task-1",
        principal_id="owner-1",
        group_id=None,
        position=0,
        name="Dad's home",
        prompt="Cast 'Dad's home' to the living room TV.",
        agent="jerv",
        domain_scopes=(),
        schedule_kind="on_place",
        schedule_freq=None,
        schedule_days=(),
        schedule_time=None,
        run_at=None,
        timezone="America/New_York",
        enabled=True,
        notify_push=True,
        home_card=True,
        next_run_at=None,
        last_run_at=None,
        created_at=NOW - timedelta(days=1),
        updated_at=NOW - timedelta(days=1),
        allowances=TaskAllowances(tools_on=(LOCATION_GROUP,)),
        place_entity_id="11111111-1111-4111-8111-111111111111",
        place_transition="enter",
    )
    base.update(over)
    return TaskInfo(**base)  # type: ignore[arg-type]


def _crossing(task: TaskInfo | None = None, *, ago: float = 60.0) -> Crossing:
    return Crossing(task=task or _task(), place_name="Home", at=NOW - timedelta(seconds=ago))


def test_a_fresh_crossing_of_an_allowed_task_fires() -> None:
    assert place_trigger.fires(_crossing(), now=NOW)


def test_a_stale_crossing_never_announces_an_old_arrival() -> None:
    # A phone uploading a backlog, or the box back from an outage.
    late = place_trigger.FRESH_S + 1
    assert not place_trigger.fires(_crossing(ago=late), now=NOW)


def test_a_task_that_just_ran_does_not_fire_twice() -> None:
    # Two devices crossing together, or a quick in-out-in at the door.
    just = _task(last_run_at=NOW - timedelta(seconds=place_trigger.COOLDOWN_S - 5))
    assert not place_trigger.fires(_crossing(just), now=NOW)
    long_ago = _task(last_run_at=NOW - timedelta(seconds=place_trigger.COOLDOWN_S + 5))
    assert place_trigger.fires(_crossing(long_ago), now=NOW)


@pytest.mark.parametrize(
    ("task", "allowed"),
    [
        (_task(), True),
        (_task(allowances=TaskAllowances()), False),
        (_task(agent="curator", allowances=TaskAllowances(), domain_scopes=("location",)), True),
        (_task(agent="curator", allowances=TaskAllowances(), domain_scopes=("general",)), False),
        (_task(agent="teacher", allowances=TaskAllowances(tools_on=(LOCATION_GROUP,))), False),
    ],
)
def test_only_a_task_allowed_to_follow_location_fires(task: TaskInfo, allowed: bool) -> None:
    assert place_trigger.follows_location(task) is allowed
    assert place_trigger.fires(_crossing(task), now=NOW) is allowed


def test_the_run_is_told_what_set_it_off_on_the_owners_clock() -> None:
    told = place_trigger.why(_crossing(ago=0))
    assert 'arrived at "Home" at 5:40 PM' in told
    left = place_trigger.why(_crossing(_task(place_transition="exit"), ago=0))
    assert 'left "Home" at 5:40 PM' in left
    utc = place_trigger.why(_crossing(_task(timezone="Not/AZone"), ago=0))
    assert "10:40 PM" in utc


class _Repo:
    def __init__(self, crossings: list[Crossing]) -> None:
        self.crossings = crossings
        self.asked: list[list[str]] = []
        self.ran: list[str] = []
        self.held_by = {}
        self.heard = set()
        self.reported = NOW

    async def claim_due(self, ctx: object, *, now: object) -> list:
        return []

    async def claim_crossings(self, ctx: object, *, subjects: list[str]) -> list[Crossing]:
        self.asked.append(list(subjects))
        # As the real claim: with no device, only a Tile's task can have a crossing.
        return [c for c in self.crossings if subjects or c.task.place_tile_uuid]

    async def mark_ran(self, ctx: object, task_id: str, *, at: datetime) -> None:
        self.ran.append(task_id)

    async def claim_device_changes(self, ctx: object) -> list:
        return []

    # A crossing waiting on a Tile check, kept as the real repo keeps it on the task row.
    held_by: dict[str, Crossing] = {}
    heard: set[str] = set()

    async def held(self, ctx: object) -> list[Crossing]:
        return list(self.held_by.values())

    async def hold(self, ctx: object, task_id: str, crossing: Crossing | None) -> None:
        if crossing is None:
            self.held_by.pop(task_id, None)
        else:
            self.held_by[task_id] = crossing

    async def phone_heard(self, ctx: object, tiles: list[str], *, since: datetime) -> set[str]:
        return self.heard & set(tiles)

    # How far the phone's uploads have caught up: by default, well past any wait.
    reported: datetime | None = NOW

    async def phone_reported_until(
        self, ctx: object, subjects: list[str], *, since: datetime
    ) -> datetime | None:
        return self.reported


class _Runner:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def run(self, ctx, task, *, trigger, why=None):  # type: ignore[no-untyped-def]
        self.calls.append({"task": task.id, "trigger": trigger, "why": why})

        class Info:
            id = f"run-{task.id}"

        return Info()


async def _owner(_maker: object) -> str:
    return "owner-1"


async def _tick(repo: _Repo, runner: _Runner, subjects=None) -> list[str]:  # type: ignore[no-untyped-def]
    return await scheduler.tasks_tick(
        maker=None,  # type: ignore[arg-type]
        repo=repo,  # type: ignore[arg-type]
        runner=runner,  # type: ignore[arg-type]
        subjects=subjects,
        now=NOW,
    )


async def test_the_tick_runs_each_firing_crossing_once_with_its_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(scheduler, "_owner_principal_id", _owner)
    stale = _crossing(_task(id="task-2"), ago=place_trigger.FRESH_S + 60)
    repo, runner = _Repo([_crossing(), stale]), _Runner()

    async def mine(ctx: object) -> list[str]:
        return ["phone-1"]

    assert await _tick(repo, runner, mine) == ["run-task-1"]
    assert repo.asked == [["phone-1"]] and repo.ran == ["task-1"]
    (call,) = runner.calls
    assert call["trigger"] == "place" and 'arrived at "Home"' in call["why"]


async def test_no_device_reader_or_no_device_reads_no_crossing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(scheduler, "_owner_principal_id", _owner)
    repo, runner = _Repo([_crossing()]), _Runner()
    assert await _tick(repo, runner) == []

    async def none(ctx: object) -> list[str]:
        return []

    async def broken(ctx: object) -> list[str]:
        raise RuntimeError("db down")

    assert await _tick(repo, runner, none) == []
    assert await _tick(repo, runner, broken) == []
    # No phone crossing was read, so no phone task's cursor was spent; a Tile's task, which
    # needs no device, is still asked after.
    assert repo.asked == [[], []] and runner.calls == []


def test_a_tile_crossing_says_which_tile_moved() -> None:
    import dataclasses

    crossing = dataclasses.replace(_crossing(ago=0), tile_name="Keys")
    told = place_trigger.why(crossing)
    assert 'the owner\'s Tile "Keys" arrived at "Home"' in told


_KEYS = "tile-keys"
_LEFT_BEHIND = {"all": [{"kind": "tile", "tile": _KEYS, "is": "behind"}]}


@pytest.mark.asyncio
async def test_a_tile_left_behind_waits_then_runs_once_the_phone_never_heard_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(scheduler, "_owner_principal_id", _owner)
    task = _task(place_transition="exit", conditions=_LEFT_BEHIND)
    repo, runner = _Repo([_crossing(task, ago=30)]), _Runner()

    async def mine(ctx: object) -> list[str]:
        return ["phone-1"]

    # Thirty seconds out: too soon to say the keys stayed home, so it is held, not run.
    assert await _tick(repo, runner, mine) == []
    assert "task-1" in repo.held_by
    # The tick a few minutes on: the crossing comes back from the task, the phone still
    # hasn't heard the keys, and it runs.
    repo.crossings = []
    repo.held_by["task-1"] = _crossing(task, ago=place_trigger.conditions.TILE_WAIT_S + 5)
    assert await _tick(repo, runner, mine) == ["run-task-1"]
    assert repo.held_by == {}


@pytest.mark.asyncio
async def test_keys_heard_on_the_phone_after_leaving_drop_the_left_behind_alert(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(scheduler, "_owner_principal_id", _owner)
    task = _task(place_transition="exit", conditions=_LEFT_BEHIND)
    repo, runner = _Repo([]), _Runner()
    repo.held_by["task-1"] = _crossing(task, ago=60)
    repo.heard = {_KEYS}

    async def mine(ctx: object) -> list[str]:
        return ["phone-1"]

    assert await _tick(repo, runner, mine) == []
    assert repo.held_by == {} and runner.calls == []


@pytest.mark.asyncio
async def test_a_crossing_outside_the_rules_days_reads_and_goes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(scheduler, "_owner_principal_id", _owner)
    # NOW is a Sunday evening in New York; the rule wants weekday mornings.
    rule = {"all": [{"kind": "days", "days": [3, 4, 5]}]}
    repo, runner = _Repo([_crossing(_task(conditions=rule))]), _Runner()

    async def mine(ctx: object) -> list[str]:
        return ["phone-1"]

    assert await _tick(repo, runner, mine) == []
    assert repo.held_by == {}


@pytest.mark.asyncio
async def test_a_held_crossing_no_longer_allowed_to_follow_location_is_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(scheduler, "_owner_principal_id", _owner)
    task = _task(conditions=_LEFT_BEHIND, allowances=TaskAllowances())
    repo, runner = _Repo([]), _Runner()
    repo.held_by["task-1"] = _crossing(task, ago=place_trigger.conditions.TILE_WAIT_S + 5)

    async def mine(ctx: object) -> list[str]:
        return ["phone-1"]

    assert await _tick(repo, runner, mine) == []
    assert repo.held_by == {}


@pytest.mark.asyncio
async def test_a_newer_crossing_that_cannot_run_leaves_the_held_one_be(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(scheduler, "_owner_principal_id", _owner)
    task = _task(place_transition="exit", conditions=_LEFT_BEHIND)
    held = _crossing(task, ago=60)
    stale = _crossing(task, ago=place_trigger.FRESH_S + 60)
    repo, runner = _Repo([stale]), _Runner()
    repo.held_by["task-1"] = held
    repo.reported = held.at + timedelta(seconds=30)  # the phone hasn't caught up yet

    async def mine(ctx: object) -> list[str]:
        return ["phone-1"]

    assert await _tick(repo, runner, mine) == []
    assert repo.held_by["task-1"] is held


@pytest.mark.asyncio
async def test_a_quiet_phone_keeps_a_left_behind_check_waiting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(scheduler, "_owner_principal_id", _owner)
    task = _task(place_transition="exit", conditions=_LEFT_BEHIND)
    repo, runner = _Repo([]), _Runner()
    repo.held_by["task-1"] = _crossing(task, ago=place_trigger.conditions.TILE_WAIT_S + 60)
    repo.reported = None

    async def mine(ctx: object) -> list[str]:
        return ["phone-1"]

    assert await _tick(repo, runner, mine) == []
    assert "task-1" in repo.held_by and runner.calls == []
