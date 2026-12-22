"""Migration 0355 against real Postgres: saved camera views and the camera activity log.

The mandatory RLS isolation test (CLAUDE.md rule 3): both tables are owner-only, and jmolt,
which runs as the owner, is refused too. Also what only SQL can prove: one watch view per
camera, a view name unique per camera without case, a task run's chat stamped 'task' with
its task, a chat or still the caller can't name stored as none, and the still's camera link.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent.session import TASK_ORIGIN, AgentSessionRepo
from jbrain.cameras.activity import ActivityEntry, CameraActivityRepo
from jbrain.cameras.views import CameraViewRepo, ViewError
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.images import GeneratedImageRepo
from jbrain.tasks.repo import TaskRepo, TaskRunRepo
from tests.conftest import docker_available
from tests.integration.test_growbot_rls import NON_OWNERS
from tests.integration.test_rls import database_url  # noqa: F401
from tests.integration.test_turn_attachments_rls import _owner_principal, maker  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

TABLES = ("camera_views", "camera_activity")


async def _owner(maker: async_sessionmaker) -> SessionContext:  # noqa: F811
    return SessionContext(principal_id=await _owner_principal(maker), principal_kind="owner")


def _jmolt(owner: SessionContext) -> SessionContext:
    return SessionContext(
        principal_id=owner.principal_id, principal_kind="owner", auth_context="jmolt"
    )


def _cam() -> str:
    # Each test its own camera: the module shares one database.
    return uuid.uuid4().hex[:12]


async def _still(maker: async_sessionmaker, owner: SessionContext, camera_id: str) -> str:  # noqa: F811
    async with scoped_session(maker, owner) as session:
        row = await GeneratedImageRepo().insert(
            session,
            blob_sha256="0" * 64,
            kind="generate",
            model="thingino",
            prompt="still from camera Porch",
            source_sha256=None,
            width=64,
            height=36,
            steps=0,
            seed=0,
            provenance="camera",
            camera_id=camera_id,
        )
        return str(row.id)


async def test_views_are_unique_per_camera_with_one_watch_view(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    owner = await _owner(maker)
    repo = CameraViewRepo(maker)
    cam, other = _cam(), _cam()
    gate = await repo.create(owner, cam, "Gate", 25, 80, watch=True)
    drive = await repo.create(owner, cam, "Drive", 150, -5)
    assert (drive.pan_pct, drive.tilt_pct) == (100, 0)
    with pytest.raises(ViewError, match="already"):
        await repo.create(owner, cam, "gate", 1, 1)
    # The same name on another camera is its own view.
    await repo.create(owner, other, "Gate", 1, 1)

    drive = await repo.update(owner, drive.id, watch=True)
    assert drive is not None and drive.is_watch
    by_name = {v.name: v for v in await repo.list(owner, cam)}
    assert not by_name["Gate"].is_watch and by_name["Drive"].is_watch
    with pytest.raises(ViewError, match="already"):
        await repo.update(owner, gate.id, name="DRIVE")
    renamed = await repo.update(owner, gate.id, name="Front gate", pan_pct=30)
    assert renamed is not None and (renamed.name, renamed.pan_pct, renamed.tilt_pct) == (
        "Front gate",
        30,
        80,
    )
    assert await repo.update(owner, str(uuid.uuid4()), name="x") is None
    assert await repo.update(owner, "not-a-uuid", name="x") is None

    assert await repo.delete(owner, gate.id) is True
    assert await repo.delete(owner, gate.id) is False
    assert await repo.delete(owner, "nope") is False
    assert [v.name for v in await repo.list(owner, cam)] == ["Drive"]

    # A camera removed in Settings takes its views; the kept ones stay.
    await repo.forget_cameras(owner, [other])
    assert await repo.list(owner, cam) == []
    assert [v.name for v in await repo.list(owner, other)] == ["Gate"]
    # The database holds the watch mark to one even past the repo.
    await repo.create(owner, other, "Bench", 1, 1, watch=True)
    async with scoped_session(maker, owner) as session:
        with pytest.raises(DBAPIError):
            await session.execute(
                text("UPDATE app.camera_views SET is_watch = true WHERE camera_id = :c"),
                {"c": other},
            )


async def test_a_camera_keeps_a_bounded_number_of_views(
    maker: async_sessionmaker,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jbrain.cameras import views as views_mod

    monkeypatch.setattr(views_mod, "MAX_VIEWS_PER_CAMERA", 2)
    owner = await _owner(maker)
    repo = CameraViewRepo(maker)
    cam = _cam()
    await repo.create(owner, cam, "A", 1, 1)
    await repo.create(owner, cam, "B", 1, 1)
    with pytest.raises(ViewError, match="at most 2"):
        await repo.create(owner, cam, "C", 1, 1)


async def test_activity_names_the_chat_and_the_task_and_the_still(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    owner = await _owner(maker)
    log = CameraActivityRepo(maker)
    sessions = AgentSessionRepo(maker)
    cam = _cam()
    chat = await sessions.create(owner, domain_scopes=[], title="Porch check", agent="jerv")
    run_chat = await sessions.create(
        owner, domain_scopes=[], title="Night watch", agent="jerv", origin=TASK_ORIGIN
    )
    task = await TaskRepo(maker).create(
        owner,
        name="Night watch",
        prompt="look at the porch",
        agent="jerv",
        domain_scopes=[],
        schedule_kind="on_demand",
        schedule_freq=None,
        schedule_days=[],
        schedule_time=None,
        run_at=None,
        timezone="UTC",
        now=datetime.now(UTC),
    )
    await TaskRunRepo(maker).start(
        owner,
        task_id=task.id,
        principal_id=owner.principal_id,
        session_id=run_chat.id,
        run_id=None,
        trigger="schedule",
    )
    still = await _still(maker, owner, cam)

    base = ActivityEntry(camera_id=cam, camera_name="Porch", kind="move", actor="jerv")
    await log.record(owner, base)
    await log.record(
        owner,
        ActivityEntry(
            camera_id=cam,
            camera_name="Porch",
            kind="look",
            actor="jerv",
            session_id=chat.id,
            to_pan=40,
            to_tilt=50,
            image_id=still,
        ),
    )
    await log.record(
        owner,
        ActivityEntry(
            camera_id=cam,
            camera_name="Porch",
            kind="move",
            action="nudge",
            actor="jerv",
            session_id=run_chat.id,
            from_pan=50,
            from_tilt=50,
            to_pan=40,
            to_tilt=50,
            view_name="Gate",
        ),
    )
    # A chat or still that does not exist is stored as none rather than refused.
    await log.record(
        owner,
        ActivityEntry(
            camera_id=cam,
            camera_name="Porch",
            kind="look",
            actor="owner",
            session_id=str(uuid.uuid4()),
            image_id=str(uuid.uuid4()),
            ok=False,
            detail="x" * 900,
        ),
    )
    rows = await log.list(owner, camera_id=cam)
    assert [r.actor for r in rows] == ["owner", "task", "jerv", "jerv"]
    stray, from_task, from_chat, bare = rows
    assert stray.session_id is None and stray.image_id is None and len(stray.detail) == 500
    assert from_task.session_id == run_chat.id and from_task.task_id == task.id
    assert from_task.task_name == "Night watch" and from_task.view_name == "Gate"
    assert (from_task.from_pan, from_task.to_pan) == (50, 40)
    assert from_chat.session_title == "Porch check" and from_chat.image_id == still
    assert from_chat.task_id is None
    assert bare.session_id is None and bare.ok

    page = await log.list(owner, camera_id=cam, limit=2)
    assert [r.id for r in page] == [stray.id, from_task.id]
    older = await log.list(owner, camera_id=cam, before=from_task.created_at)
    assert [r.id for r in older] == [from_chat.id, bare.id]
    assert all(r.camera_id == cam for r in await log.list(owner, camera_id=cam))
    assert len(await log.list(owner)) >= 4

    # The still keeps its camera as a link.
    async with scoped_session(maker, owner) as session:
        got = await GeneratedImageRepo().get(session, still)
    assert got is not None and got.camera_id == cam


async def test_nobody_but_the_owner_reads_or_writes_them(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    owner = await _owner(maker)
    views = CameraViewRepo(maker)
    log = CameraActivityRepo(maker)
    cam = _cam()
    view = await views.create(owner, cam, "Gate", 1, 1)
    entry = ActivityEntry(camera_id=cam, camera_name="Porch", kind="look", actor="owner")
    await log.record(owner, entry)

    for ctx in [*NON_OWNERS, _jmolt(owner)]:
        assert await views.list(ctx, cam) == [], ctx
        assert await log.list(ctx, camera_id=cam) == [], ctx
        with pytest.raises(DBAPIError):
            await views.create(ctx, cam, f"Mine {uuid.uuid4().hex[:6]}", 1, 1)
        with pytest.raises(DBAPIError):
            await log.record(ctx, entry)
        assert await views.update(ctx, view.id, name="Taken") is None, ctx
        assert await views.delete(ctx, view.id) is False, ctx
        async with scoped_session(maker, ctx) as session:
            for table in TABLES:
                gone = await session.execute(text(f"DELETE FROM app.{table}"))
                assert gone.rowcount == 0, (table, ctx)  # type: ignore[attr-defined]
    assert [v.name for v in await views.list(owner, cam)] == ["Gate"]
    assert len(await log.list(owner, camera_id=cam)) == 1
