"""Owner-scoped CRUD for tasks + task runs, on RLS-scoped sessions.

Tasks are owner-only metadata (RLS `is_owner()`), so every query flows through
`scoped_session` under an owner context. `next_run_at` is recomputed on create /
update / claim from the schedule spec via `tasks.schedule.next_run_after`.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.tasks import Task, TaskGroup, TaskRun
from jbrain.tasks.allowances import TaskAllowances, parse
from jbrain.tasks.schedule import next_run_after, spec_from

_SUMMARY_LEN = 240


@dataclass(frozen=True)
class TaskGroupInfo:
    id: str
    name: str
    position: int


@dataclass(frozen=True)
class TaskInfo:
    id: str
    principal_id: str
    group_id: str | None
    position: int
    name: str
    prompt: str
    agent: str
    domain_scopes: tuple[str, ...]
    schedule_kind: str
    schedule_freq: str | None
    schedule_days: tuple[int, ...]
    schedule_time: str | None
    run_at: datetime | None
    timezone: str
    enabled: bool
    notify_push: bool
    home_card: bool
    next_run_at: datetime | None
    last_run_at: datetime | None
    created_at: datetime
    updated_at: datetime
    # The radio command, when `schedule_kind == "on_command"` (APRS_CONTROL_PLAN.md P4).
    # `command_key` is deliberately ABSENT: the secret has no reader outside the verify
    # path, which reads the table directly, so it never travels through a DTO the API
    # serializes.
    command_word: str | None = None
    command_callsign: str | None = None
    command_days: tuple[int, ...] = ()
    command_from: str | None = None
    command_until: str | None = None
    command_once: bool = False
    command_counter: int = 0
    command_failures: int = 0
    command_last_at: datetime | None = None
    allowances: TaskAllowances = TaskAllowances()
    # The place trigger, when `schedule_kind == "on_place"` (tasks/place_trigger.py).
    place_entity_id: str | None = None
    place_transition: str | None = None
    # One of the owner's Tiles whose crossing fires it instead of their phone's (T6).
    place_tile_uuid: str | None = None
    # The "only if" rule tree (tasks/conditions.py); None runs on every crossing.
    conditions: dict[str, Any] | None = None
    # The device trigger, when `schedule_kind == "on_device"` (tasks/device_trigger.py): a
    # watched home-network device, None once the owner stopped watching it, and "online" or
    # "offline".
    device_id: str | None = None
    device_transition: str | None = None


@dataclass(frozen=True)
class TaskRunInfo:
    id: str
    task_id: str
    session_id: str | None
    run_id: str | None
    status: str
    trigger: str
    summary: str
    error: str | None
    step_count: int
    cost_tokens: int
    started_at: datetime
    ended_at: datetime | None


def _info(row: Task) -> TaskInfo:
    return TaskInfo(
        id=str(row.id),
        principal_id=str(row.principal_id),
        group_id=str(row.group_id) if row.group_id is not None else None,
        position=row.position,
        name=row.name,
        prompt=row.prompt,
        agent=row.agent,
        domain_scopes=tuple(row.domain_scopes),
        schedule_kind=row.schedule_kind,
        schedule_freq=row.schedule_freq,
        schedule_days=tuple(row.schedule_days),
        schedule_time=row.schedule_time,
        run_at=row.run_at,
        timezone=row.timezone,
        enabled=row.enabled,
        notify_push=row.notify_push,
        home_card=row.home_card,
        next_run_at=row.next_run_at,
        last_run_at=row.last_run_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
        command_word=row.command_word,
        command_callsign=row.command_callsign,
        command_days=tuple(row.command_days or ()),
        command_from=row.command_from,
        command_until=row.command_until,
        command_once=bool(row.command_once),
        command_counter=int(row.command_counter or 0),
        command_failures=int(row.command_failures or 0),
        command_last_at=row.command_last_at,
        allowances=parse(row.allowances),
        place_entity_id=str(row.place_entity_id) if row.place_entity_id is not None else None,
        place_transition=row.place_transition,
        place_tile_uuid=row.place_tile_uuid,
        conditions=row.conditions,
        device_id=str(row.device_id) if row.device_id is not None else None,
        device_transition=row.device_transition,
    )


def _run_info(row: TaskRun) -> TaskRunInfo:
    return TaskRunInfo(
        id=str(row.id),
        task_id=str(row.task_id),
        session_id=str(row.session_id) if row.session_id is not None else None,
        run_id=str(row.run_id) if row.run_id is not None else None,
        status=row.status,
        trigger=row.trigger,
        summary=row.summary,
        error=row.error,
        step_count=row.step_count,
        cost_tokens=row.cost_tokens,
        started_at=row.started_at,
        ended_at=row.ended_at,
    )


def _compute_next(row_or_fields: TaskInfo | Task, *, now: datetime) -> datetime | None:
    """The next fire instant for a task from its (already-validated) schedule fields.
    Disabled tasks never fire; the schedule module decides the rest."""
    enabled = row_or_fields.enabled
    if not enabled:
        return None
    spec = spec_from(
        kind=row_or_fields.schedule_kind,
        freq=row_or_fields.schedule_freq,
        days=row_or_fields.schedule_days,
        time=row_or_fields.schedule_time,
        run_at=row_or_fields.run_at,
        tz=row_or_fields.timezone,
    )
    return next_run_after(spec, now)


async def _next_position(session: AsyncSession, principal_id: str, group_id: str | None) -> int:
    """The append index for a new task in `group_id` (NULL = Ungrouped): one past the
    current max within that bucket, or 0 when the bucket is empty."""
    gid = uuid.UUID(group_id) if group_id else None
    cond = Task.group_id.is_(None) if gid is None else (Task.group_id == gid)
    top = (await session.execute(select(func.max(Task.position)).where(cond))).scalar()
    return 0 if top is None else int(top) + 1


@dataclass(frozen=True)
class Crossing:
    """A place task's newest unread crossing: where, and when the fix that made it was taken."""

    task: TaskInfo
    place_name: str
    at: datetime
    # The Tile that crossed, by the name it had then; None for the owner's own phone.
    tile_name: str | None = None
    # When the box recorded the crossing's event: the key that finds it again.
    event_at: datetime | None = None


# The newest crossing of this place, this way, by one of the owner's devices, since the cursor;
# `newest` is the event's own time, which is what the cursor moves to.
_BEFORE_ANY = datetime(1970, 1, 1, tzinfo=UTC)
_CROSSING_SQL = text(
    "SELECT e.occurred_at AS newest,"
    "   CAST(e.payload->>'captured_at' AS timestamptz) AS captured_at,"
    "   ent.canonical_name AS place_name"
    " FROM app.events e"
    # Two parameters for the one id: Postgres types a parameter by its first use, so a shared
    # one would be a uuid against the payload's text.
    " LEFT JOIN app.entities ent ON ent.id = CAST(:eid_uuid AS uuid)"
    " WHERE e.type = 'location.geofence_transition' AND e.domain_code = 'location'"
    "   AND e.payload->>'place_entity_id' = :eid"
    "   AND e.payload->>'transition' = :transition"
    "   AND e.payload->>'subject_id' = ANY(:subjects)"
    "   AND e.occurred_at > :seen"
    " ORDER BY e.occurred_at DESC LIMIT 1"
)

# The same, for a task about one of the owner's Tiles (tile_trackers/places.py).
_TILE_CROSSING_SQL = text(
    "SELECT e.occurred_at AS newest,"
    "   CAST(e.payload->>'captured_at' AS timestamptz) AS captured_at,"
    "   e.payload->>'tile_name' AS tile_name,"
    "   ent.canonical_name AS place_name"
    " FROM app.events e"
    " LEFT JOIN app.entities ent ON ent.id = CAST(:eid_uuid AS uuid)"
    " WHERE e.type = 'location.tile_transition' AND e.domain_code = 'location'"
    "   AND e.payload->>'place_entity_id' = :eid"
    "   AND e.payload->>'transition' = :transition"
    "   AND e.payload->>'tile_uuid' = :tile"
    "   AND e.occurred_at > :seen"
    " ORDER BY e.occurred_at DESC LIMIT 1"
)


# The names a held crossing's run is told, read again from where they live: the place's
# entity, and the Tile's crossing event (by the Tile and when the box recorded it).
_HELD_NAMES_SQL = text(
    "SELECT ent.canonical_name AS place_name,"
    "   (SELECT e.payload->>'tile_name' FROM app.events e"
    "     WHERE e.type = 'location.tile_transition' AND e.domain_code = 'location'"
    "       AND e.payload->>'tile_uuid' = CAST(:tile AS text) AND e.occurred_at = :event_at"
    "     LIMIT 1) AS tile_name"
    " FROM (SELECT 1) one"
    " LEFT JOIN app.entities ent ON ent.id = CAST(:eid_uuid AS uuid)"
)
# Capped by when the box got each fix, as a crossing's own time is: a phone clock running fast
# must not read as caught up before its Tile hearings arrived.
_REPORTED_SQL = text(
    "SELECT max(LEAST(captured_at, received_at)) FROM app.location_fixes"
    " WHERE subject_id = ANY(CAST(:subjects AS uuid[])) AND captured_at > :since"
)
_PHONE_HEARD_SQL = text(
    "SELECT DISTINCT tile_uuid FROM app.tile_sightings"
    " WHERE source = 'phone' AND tile_uuid = ANY(:tiles) AND last_at > :since"
)


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


@dataclass(frozen=True)
class DeviceChange:
    """A device task's newest unread change: which device, and when the box saw it happen.

    For "online", `noticed_at` is when the box first saw it back and `last_seen_at` its newest
    answer since; for "offline", `last_seen_at` is when it really left and `noticed_at` when
    the box decided so, its wait later."""

    task: TaskInfo
    device_name: str
    noticed_at: datetime
    last_seen_at: datetime
    # The device's own wait before it counts as offline, so a departure decided long after
    # it (the box was down) can be told from one decided on time.
    offline_after_s: int = 0


# A device's newest change of the task's direction past its cursor: a stretch online opened
# (online) or closed (offline). `newest` is what the cursor moves to; the box wrote both
# times itself, so no device's clock can date one ahead.
_DEVICE_ONLINE_SQL = text(
    "SELECT s.online_at AS newest, s.online_at AS noticed_at, s.last_seen_at, d.name,"
    "   d.offline_after_s"
    " FROM app.lan_device_spans s JOIN app.lan_devices d ON d.id = s.device_id"
    " WHERE s.device_id = :device AND s.online_at > :seen"
    " ORDER BY s.online_at DESC LIMIT 1"
)
# Stretches never overlap and only the newest can be open, so the newest closed one is the
# newest by `online_at`: that walks the (device_id, online_at DESC) index for one row, and
# whether it closed past the cursor is checked on that row.
_DEVICE_OFFLINE_SQL = text(
    "SELECT s.closed_at AS newest, s.closed_at AS noticed_at, s.offline_at AS last_seen_at,"
    "   d.name, d.offline_after_s"
    " FROM app.lan_device_spans s JOIN app.lan_devices d ON d.id = s.device_id"
    " WHERE s.device_id = :device AND s.closed_at IS NOT NULL"
    " ORDER BY s.online_at DESC LIMIT 1"
)


def _device_aim(row: Task) -> tuple[object, ...]:
    return (row.schedule_kind, row.device_id, row.device_transition, row.enabled)


def _place_aim(row: Task) -> tuple[object, ...]:
    return (
        row.schedule_kind,
        row.place_entity_id,
        row.place_transition,
        row.place_tile_uuid,
        row.enabled,
    )


class TaskGroupRepo:
    """Owner-scoped CRUD for the task buckets (RLS `is_owner()`). Groups carry only a
    name + display `position`; task membership lives on `Task.group_id`."""

    def __init__(self, maker: async_sessionmaker[AsyncSession]):
        self._maker = maker

    def _group_info(self, row: TaskGroup) -> TaskGroupInfo:
        return TaskGroupInfo(id=str(row.id), name=row.name, position=row.position)

    async def list(self, ctx: SessionContext) -> list[TaskGroupInfo]:
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                (
                    await session.execute(
                        select(TaskGroup).order_by(TaskGroup.position, TaskGroup.created_at)
                    )
                )
                .scalars()
                .all()
            )
            return [self._group_info(r) for r in rows]

    async def create(self, ctx: SessionContext, *, name: str) -> TaskGroupInfo:
        async with scoped_session(self._maker, ctx) as session:
            top = (await session.execute(select(func.max(TaskGroup.position)))).scalar()
            row = TaskGroup(
                principal_id=uuid.UUID(ctx.principal_id),
                name=name,
                position=0 if top is None else int(top) + 1,
            )
            session.add(row)
            await session.flush()
            await session.refresh(row)
            return self._group_info(row)

    async def rename(
        self, ctx: SessionContext, group_id: str, *, name: str
    ) -> TaskGroupInfo | None:
        now = datetime.now(UTC)
        async with scoped_session(self._maker, ctx) as session:
            row = await session.get(TaskGroup, uuid.UUID(group_id))
            if row is None:
                return None
            row.name = name
            row.updated_at = now
            await session.flush()
            await session.refresh(row)
            return self._group_info(row)

    async def delete(self, ctx: SessionContext, group_id: str) -> None:
        # Tasks in the group are SET NULL by the FK (they fall to Ungrouped), never
        # deleted — deleting a bucket must not lose the owner's tasks.
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(delete(TaskGroup).where(TaskGroup.id == uuid.UUID(group_id)))


class TaskRepo:
    def __init__(self, maker: async_sessionmaker[AsyncSession]):
        self._maker = maker

    async def create(
        self,
        ctx: SessionContext,
        *,
        name: str,
        prompt: str,
        agent: str,
        domain_scopes: Sequence[str],
        schedule_kind: str,
        schedule_freq: str | None,
        schedule_days: Sequence[int],
        schedule_time: str | None,
        run_at: datetime | None,
        timezone: str,
        enabled: bool = True,
        notify_push: bool = True,
        home_card: bool = True,
        command_word: str | None = None,
        command_callsign: str | None = None,
        command_key: str | None = None,
        command_days: Sequence[int] = (),
        command_from: str | None = None,
        command_until: str | None = None,
        command_once: bool = False,
        allowances: TaskAllowances | None = None,
        place_entity_id: str | None = None,
        place_transition: str | None = None,
        place_tile_uuid: str | None = None,
        conditions: dict[str, Any] | None = None,
        device_id: str | None = None,
        device_transition: str | None = None,
        now: datetime | None = None,
    ) -> TaskInfo:
        now = now or datetime.now(UTC)
        row = Task(
            principal_id=uuid.UUID(ctx.principal_id),
            name=name,
            prompt=prompt,
            agent=agent,
            domain_scopes=list(domain_scopes),
            schedule_kind=schedule_kind,
            schedule_freq=schedule_freq,
            schedule_days=list(schedule_days),
            schedule_time=schedule_time,
            run_at=run_at,
            timezone=timezone,
            enabled=enabled,
            notify_push=notify_push,
            home_card=home_card,
            command_word=command_word,
            command_callsign=command_callsign,
            command_key=command_key,
            command_days=list(command_days),
            command_from=command_from,
            command_until=command_until,
            command_once=command_once,
            allowances=(allowances or TaskAllowances()).to_json(),
            place_entity_id=uuid.UUID(place_entity_id) if place_entity_id else None,
            place_transition=place_transition,
            place_tile_uuid=place_tile_uuid,
            conditions=conditions or None,
            # Crossings before the task existed are not its to read.
            place_seen_at=now if schedule_kind == "on_place" else None,
            device_id=uuid.UUID(device_id) if device_id else None,
            device_transition=device_transition,
            # Nor are a device's changes before it.
            device_seen_at=now if schedule_kind == "on_device" else None,
        )
        row.next_run_at = _compute_next(_info(row), now=now) if enabled else None
        async with scoped_session(self._maker, ctx) as session:
            # A new task appends to the end of the Ungrouped bucket (group_id NULL).
            row.position = await _next_position(session, ctx.principal_id, None)
            session.add(row)
            await session.flush()
            await session.refresh(row)
            return _info(row)

    async def list(self, ctx: SessionContext) -> list[TaskInfo]:
        # Ordered by intra-group position first (the persisted reorder), then newest
        # for the tiebreak; the client buckets by group, so cross-group interleaving
        # of equal positions is immaterial.
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                (
                    await session.execute(
                        select(Task).order_by(Task.position, Task.created_at.desc())
                    )
                )
                .scalars()
                .all()
            )
            return [_info(r) for r in rows]

    async def reorder(
        self, ctx: SessionContext, *, group_id: str | None, task_ids: Sequence[str]
    ) -> list[TaskInfo]:
        """Set the authoritative membership + order for one group's list: each id in
        `task_ids` is moved into `group_id` (NULL = Ungrouped) at its list index. This
        one call serves both a within-group reorder and a "Move to…" (the client sends
        the destination group's full ordered id list with the moved task appended).
        Ids not owned by the caller are silently skipped (RLS hides them)."""
        gid = uuid.UUID(group_id) if group_id else None
        moved: list[TaskInfo] = []
        async with scoped_session(self._maker, ctx) as session:
            if gid is not None:  # a real group must exist and belong to the owner
                grp = await session.get(TaskGroup, gid)
                if grp is None:
                    return []
            for i, tid in enumerate(task_ids):
                row = await session.get(Task, uuid.UUID(tid))
                if row is None:
                    continue
                row.group_id = gid
                row.position = i
                moved.append(_info(row))
            await session.flush()
        return moved

    async def get(self, ctx: SessionContext, task_id: str) -> TaskInfo | None:
        async with scoped_session(self._maker, ctx) as session:
            row = await session.get(Task, uuid.UUID(task_id))
            return _info(row) if row is not None else None

    async def update(
        self, ctx: SessionContext, task_id: str, *, now: datetime | None = None, **fields: object
    ) -> TaskInfo | None:
        """Patch the given columns, then recompute `next_run_at` from the resulting
        schedule. Unknown keys are ignored; only present keys are written."""
        now = now or datetime.now(UTC)
        cols = {
            k: fields[k]
            for k in (
                "name",
                "prompt",
                "agent",
                "domain_scopes",
                "schedule_kind",
                "schedule_freq",
                "schedule_days",
                "schedule_time",
                "run_at",
                "timezone",
                "enabled",
                "notify_push",
                "home_card",
                "command_word",
                "command_callsign",
                # `command_key` is here so a ROTATE can write it; nothing reads it back
                # out through this path, and the API never accepts one from a client.
                "command_key",
                "command_days",
                "command_from",
                "command_until",
                "command_once",
                "command_counter",
                "command_failures",
                "allowances",
                "place_entity_id",
                "place_transition",
                "place_tile_uuid",
                "conditions",
                "device_id",
                "device_transition",
            )
            if k in fields
        }
        allow = cols.get("allowances")
        if isinstance(allow, TaskAllowances):
            cols["allowances"] = allow.to_json()
        if isinstance(cols.get("place_entity_id"), str):
            cols["place_entity_id"] = uuid.UUID(str(cols["place_entity_id"]))
        if isinstance(cols.get("device_id"), str):
            cols["device_id"] = uuid.UUID(str(cols["device_id"]))
        async with scoped_session(self._maker, ctx) as session:
            row = await session.get(Task, uuid.UUID(task_id))
            if row is None:
                return None
            was = _place_aim(row)
            was_device = _device_aim(row)
            for k, v in cols.items():
                setattr(row, k, list(v) if isinstance(v, (list, tuple)) else v)
            # A place trigger newly armed, re-aimed or switched back on reads from now: a
            # crossing made before the owner pointed it there is not its to fire on.
            if row.schedule_kind == "on_place" and _place_aim(row) != was:
                row.place_seen_at = now
            # The same for a device trigger: a change from before it was pointed there isn't
            # its to fire on, nor one made while it was off.
            if row.schedule_kind == "on_device" and _device_aim(row) != was_device:
                row.device_seen_at = now
            # A crossing held for a Tile check was judged by the rule and aim it had; an edit
            # to either drops it rather than run it on a rule it no longer fits.
            if _place_aim(row) != was or "conditions" in cols:
                row.place_pending = None
            row.updated_at = now
            row.next_run_at = _compute_next(_info(row), now=now)
            await session.flush()
            await session.refresh(row)
            return _info(row)

    async def delete(self, ctx: SessionContext, task_id: str) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(delete(Task).where(Task.id == uuid.UUID(task_id)))

    async def claim_due(self, ctx: SessionContext, *, now: datetime) -> list[TaskInfo]:
        """Atomically claim every enabled task due at `now` and advance each one's
        `next_run_at` before releasing the lock, so a concurrent ticker can't double-
        fire it. The heavy agent run happens *after* this returns, outside the lock.
        A one-off advances to NULL (it has no next)."""
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                (
                    await session.execute(
                        select(Task)
                        .where(Task.enabled.is_(True), Task.next_run_at <= now)
                        .order_by(Task.next_run_at)
                        .with_for_update(skip_locked=True)
                    )
                )
                .scalars()
                .all()
            )
            claimed = [_info(r) for r in rows]
            for r in rows:
                r.next_run_at = _compute_next(_info(r), now=now)
            return claimed

    async def claim_crossings(
        self, ctx: SessionContext, *, subjects: Sequence[str]
    ) -> list[Crossing]:
        """Every enabled place task with a crossing it hasn't read yet, by one of `subjects`
        (the owner's own devices): its newest such crossing, and the task's cursor moved past
        every one it read, before the lock is released, so a re-entrant tick can't read one
        twice. Whether a crossing still fires (fresh enough, not just fired, allowed to follow
        location) is `place_trigger`'s call; a read one is spent either way."""
        found: list[Crossing] = []
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                (
                    await session.execute(
                        select(Task)
                        .where(Task.enabled.is_(True), Task.schedule_kind == "on_place")
                        .with_for_update(skip_locked=True)
                    )
                )
                .scalars()
                .all()
            )
            for row in rows:
                if row.place_entity_id is None:
                    continue
                aim = {
                    "eid": str(row.place_entity_id),
                    "eid_uuid": row.place_entity_id,
                    "transition": row.place_transition,
                    # A plain bound, so the index walk stops at the cursor.
                    "seen": row.place_seen_at or _BEFORE_ANY,
                }
                if row.place_tile_uuid is not None:
                    sql, params = _TILE_CROSSING_SQL, {**aim, "tile": row.place_tile_uuid}
                elif subjects:
                    sql, params = _CROSSING_SQL, {**aim, "subjects": list(subjects)}
                else:
                    continue
                hit = (await session.execute(sql, params)).first()
                if hit is None:
                    continue
                row.place_seen_at = hit.newest
                found.append(
                    Crossing(
                        task=_info(row),
                        place_name=hit.place_name or "a saved place",
                        # The phone's own clock dates the fix; one set ahead would make any
                        # crossing look fresh, so the box's receipt time caps it.
                        at=min(hit.captured_at or hit.newest, hit.newest),
                        tile_name=getattr(hit, "tile_name", None) if row.place_tile_uuid else None,
                        event_at=hit.newest,
                    )
                )
        return found

    async def claim_device_changes(self, ctx: SessionContext) -> list[DeviceChange]:
        """Every enabled device task with a change of its device it hasn't read yet: the
        newest such change, with the task's cursor moved past it before the lock is released,
        as `claim_crossings` does. A task whose device is no longer watched reads nothing.

        The history is behind the location firewall, so only a full owner's session reads
        any; on any other this finds nothing and moves no cursor."""
        found: list[DeviceChange] = []
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                (
                    await session.execute(
                        select(Task)
                        .where(
                            Task.enabled.is_(True),
                            Task.schedule_kind == "on_device",
                            Task.device_id.is_not(None),
                        )
                        .with_for_update(skip_locked=True)
                    )
                )
                .scalars()
                .all()
            )
            for row in rows:
                if row.device_transition == "online":
                    sql = _DEVICE_ONLINE_SQL
                elif row.device_transition == "offline":
                    sql = _DEVICE_OFFLINE_SQL
                else:
                    continue
                seen = row.device_seen_at or _BEFORE_ANY
                hit = (await session.execute(sql, {"device": row.device_id, "seen": seen})).first()
                if hit is None or hit.newest <= seen:
                    continue
                row.device_seen_at = hit.newest
                found.append(
                    DeviceChange(
                        task=_info(row),
                        device_name=hit.name,
                        noticed_at=hit.noticed_at,
                        last_seen_at=hit.last_seen_at,
                        offline_after_s=int(hit.offline_after_s),
                    )
                )
        return found

    async def hold(self, ctx: SessionContext, task_id: str, crossing: Crossing | None) -> None:
        """Keep a crossing that is waiting on a Tile check, or drop it (None).

        Only its times are kept. `app.tasks` is the owner's but not behind the location
        firewall, so the place and Tile names stay in the events, read again by `held` on the
        location-scoped session; the time is no more than `place_seen_at` already says."""
        held = (
            None
            if crossing is None
            else {
                "at": crossing.at.isoformat(),
                "event_at": (crossing.event_at or crossing.at).isoformat(),
            }
        )
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                update(Task).where(Task.id == uuid.UUID(task_id)).values(place_pending=held)
            )

    async def held(self, ctx: SessionContext) -> list[Crossing]:
        """The crossings still waiting on a Tile check, one per enabled place task."""
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                (
                    await session.execute(
                        select(Task).where(
                            Task.enabled.is_(True),
                            Task.schedule_kind == "on_place",
                            Task.place_pending.is_not(None),
                        )
                    )
                )
                .scalars()
                .all()
            )
            out: list[Crossing] = []
            for row in rows:
                held = row.place_pending or {}
                try:
                    at = datetime.fromisoformat(str(held.get("at")))
                    event_at = datetime.fromisoformat(str(held.get("event_at")))
                except ValueError:
                    continue
                names = (
                    await session.execute(
                        _HELD_NAMES_SQL,
                        {
                            "eid_uuid": row.place_entity_id,
                            "tile": row.place_tile_uuid,
                            "event_at": event_at,
                        },
                    )
                ).first()
                out.append(
                    Crossing(
                        task=_info(row),
                        place_name=(names.place_name if names else None) or "a saved place",
                        at=at,
                        tile_name=names.tile_name if names and row.place_tile_uuid else None,
                        event_at=event_at,
                    )
                )
        return out

    async def phone_heard(
        self, ctx: SessionContext, tiles: Sequence[str], *, since: datetime
    ) -> set[str]:
        """Which of `tiles` the owner's phone has heard since `since`: the sign a Tile left
        with him. The box's own scanner doesn't count, since it hears what stays home."""
        if not tiles:
            return set()
        async with scoped_session(self._maker, ctx) as session:
            rows = await session.execute(_PHONE_HEARD_SQL, {"tiles": list(tiles), "since": since})
            return {r.tile_uuid for r in rows}

    async def phone_reported_until(
        self, ctx: SessionContext, subjects: Sequence[str], *, since: datetime
    ) -> datetime | None:
        """The newest fix the owner's own devices have sent since `since`: how far their
        uploads, and the Tile hearings that ride with them, have caught up."""
        ids = [s for s in subjects if _is_uuid(s)]
        if not ids:
            return None
        async with scoped_session(self._maker, ctx) as session:
            return (
                await session.execute(_REPORTED_SQL, {"subjects": ids, "since": since})
            ).scalar()

    async def mark_ran(self, ctx: SessionContext, task_id: str, *, at: datetime) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                update(Task).where(Task.id == uuid.UUID(task_id)).values(last_run_at=at)
            )


class TaskRunRepo:
    def __init__(self, maker: async_sessionmaker[AsyncSession]):
        self._maker = maker

    async def start(
        self,
        ctx: SessionContext,
        *,
        task_id: str,
        principal_id: str,
        session_id: str | None,
        run_id: str | None,
        trigger: str,
    ) -> str:
        async with scoped_session(self._maker, ctx) as session:
            row = TaskRun(
                task_id=uuid.UUID(task_id),
                principal_id=uuid.UUID(principal_id),
                session_id=uuid.UUID(session_id) if session_id else None,
                run_id=uuid.UUID(run_id) if run_id else None,
                status="running",
                trigger=trigger,
            )
            session.add(row)
            await session.flush()
            return str(row.id)

    async def finish(
        self,
        ctx: SessionContext,
        run_id: str,
        *,
        status: str,
        summary: str = "",
        error: str | None = None,
        step_count: int = 0,
        cost_tokens: int = 0,
    ) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                update(TaskRun)
                .where(TaskRun.id == uuid.UUID(run_id))
                .values(
                    status=status,
                    summary=summary[:_SUMMARY_LEN],
                    error=error,
                    step_count=step_count,
                    cost_tokens=cost_tokens,
                    ended_at=datetime.now(UTC),
                )
            )

    async def latest_per_task(
        self, ctx: SessionContext, task_ids: Sequence[str]
    ) -> dict[str, TaskRunInfo]:
        """The most recent FINISHED run for each of `task_ids` (by `started_at`),
        keyed by task id. Tasks that have never run — or whose only run is still in
        flight — are absent. Backs the Tasks card's always-visible "latest result"
        band, so the newest session is one tap away without expanding the card. An
        in-flight run (NULL `ended_at`) is excluded, so the band keeps showing the
        last completed result until the new run's turn finishes (not on start)."""
        if not task_ids:
            return {}
        ids = [uuid.UUID(t) for t in task_ids]
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                (
                    await session.execute(
                        select(TaskRun)
                        .where(TaskRun.task_id.in_(ids), TaskRun.ended_at.isnot(None))
                        .order_by(TaskRun.task_id, TaskRun.started_at.desc())
                        .distinct(TaskRun.task_id)
                    )
                )
                .scalars()
                .all()
            )
            return {str(r.task_id): _run_info(r) for r in rows}

    async def task_for_session(self, ctx: SessionContext, session_id: str) -> str | None:
        """The task whose run opened this chat, if a task's run did."""
        async with scoped_session(self._maker, ctx) as session:
            found = await session.scalar(
                select(TaskRun.task_id)
                .where(TaskRun.session_id == uuid.UUID(session_id))
                .order_by(TaskRun.started_at.desc())
                .limit(1)
            )
            return str(found) if found is not None else None

    async def list_for_task(
        self, ctx: SessionContext, task_id: str, *, limit: int = 20
    ) -> list[TaskRunInfo]:
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                (
                    await session.execute(
                        select(TaskRun)
                        .where(TaskRun.task_id == uuid.UUID(task_id))
                        .order_by(TaskRun.started_at.desc())
                        .limit(limit)
                    )
                )
                .scalars()
                .all()
            )
            return [_run_info(r) for r in rows]
