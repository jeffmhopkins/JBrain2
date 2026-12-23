"""Migration 0364 against real Postgres: door conversations (DOOR_TALK_PLAN.md §8).

The mandatory RLS isolation test (CLAUDE.md rule 3): the table is owner-only, and jmolt,
which runs as the owner, is refused too. Also what only SQL can prove: the lines written as
the conversation goes and finished with its summary and recording, newest first per camera,
a restart's live rows ended, the motion event that started one let go when it goes, junk
refused by the table's checks, and retention by the camera's motion setting: an old ended
conversation and its recording gone, a live one never.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
import sqlalchemy
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.cameras.motion_rules import DetectionSettings
from jbrain.cameras.motion_store import MotionEventRepo, MotionSettingsRepo, NewEvent
from jbrain.cameras.retention import sweep_cameras
from jbrain.db.session import SessionContext, scoped_session
from jbrain.doortalk.persona import Line
from jbrain.doortalk.store import DoorTalkRepo
from jbrain.storage import FsBlobStore
from tests.conftest import docker_available
from tests.integration.test_growbot_rls import NON_OWNERS
from tests.integration.test_rls import _admin_url, _Cluster, _pg_cluster, database_url  # noqa: F401
from tests.integration.test_turn_attachments_rls import _owner_principal, maker  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


async def _owner(maker: async_sessionmaker) -> SessionContext:  # noqa: F811
    return SessionContext(principal_id=await _owner_principal(maker), principal_kind="owner")


def _jmolt(owner: SessionContext) -> SessionContext:
    return SessionContext(
        principal_id=owner.principal_id, principal_kind="owner", auth_context="jmolt"
    )


def _cam() -> str:
    return uuid.uuid4().hex[:12]


@pytest.fixture
def admin(_pg_cluster: _Cluster, database_url: str) -> Iterator[sqlalchemy.Engine]:  # noqa: F811
    dbname = database_url.rsplit("/", 1)[1]
    engine = sqlalchemy.create_engine(_admin_url(_pg_cluster, dbname, driver="psycopg"))
    yield engine
    engine.dispose()


def _age(admin: sqlalchemy.Engine, ids: list[str], days: float) -> None:
    with admin.begin() as conn:
        conn.execute(
            text(
                "UPDATE app.door_talks SET created_at = now() - make_interval(secs => :s)"
                " WHERE id = ANY(CAST(:ids AS uuid[]))"
            ),
            {"s": days * 86400, "ids": ids},
        )


async def test_a_conversation_is_written_as_it_goes_and_finished(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    owner = await _owner(maker)
    repo = DoorTalkRepo(maker)
    events = MotionEventRepo(maker)
    cam = _cam()
    event = await events.record(
        owner, NewEvent(camera_id=cam, camera_name="Front door", source="webhook", outcome="wake")
    )
    talk = await repo.create(
        owner, camera_id=cam, camera_name="Front door", started_by="motion", event_id=event.id
    )
    assert (talk.state, talk.lines, talk.event_id) == ("live", [], event.id)

    said = [Line("jerv", "Hi, this is recorded."), Line("visitor", "Package for you")]
    await repo.save_lines(owner, talk.id, said, taken_over=False)
    mid = await repo.get(owner, talk.id)
    assert mid is not None and mid.lines == [
        {"who": "jerv", "text": "Hi, this is recorded."},
        {"who": "visitor", "text": "Package for you"},
    ]
    await repo.finish(
        owner,
        talk.id,
        lines=[*said, Line("owner", "Thanks!")],
        reason="goodbye",
        summary="A courier left a package.",
        taken_over=True,
        audio_sha256="a" * 64,
        audio_s=12.5,
    )
    done = await repo.get(owner, talk.id)
    assert done is not None
    assert (done.state, done.end_reason) == ("ended", "goodbye")
    assert done.summary == "A courier left a package."
    assert done.taken_over and done.audio_sha256 == "a" * 64 and done.audio_s == 12.5
    assert done.ended_at is not None and len(done.lines) == 3

    other = await repo.create(owner, camera_id=_cam(), camera_name="Back", started_by="owner")
    mine = await repo.recent(owner, camera_id=cam)
    assert [t.id for t in mine] == [talk.id]
    everyone = [t.id for t in await repo.recent(owner, limit=100)]
    assert everyone.index(other.id) < everyone.index(talk.id)

    # The motion event going lets go of it; the conversation stays.
    async with scoped_session(maker, owner) as session:
        await session.execute(
            text("DELETE FROM app.camera_motion_events WHERE id = CAST(:i AS uuid)"),
            {"i": event.id},
        )
    kept = await repo.get(owner, talk.id)
    assert kept is not None and kept.event_id is None


async def test_a_restart_ends_what_was_live(maker: async_sessionmaker) -> None:  # noqa: F811
    owner = await _owner(maker)
    repo = DoorTalkRepo(maker)
    talk = await repo.create(owner, camera_id=_cam(), camera_name="Porch", started_by="sound")
    assert await repo.end_stale(owner) >= 1
    ended = await repo.get(owner, talk.id)
    assert ended is not None and (ended.state, ended.end_reason) == ("ended", "restarted")


async def test_the_table_refuses_junk(maker: async_sessionmaker) -> None:  # noqa: F811
    owner = await _owner(maker)
    bad = [
        ("started_by", "'robot'"),
        ("state", "'paused'"),
        ("audio_sha256", "'not-a-digest'"),
        ("lines", "'{}'::jsonb"),
        ("summary", "repeat('x', 501)"),
    ]
    for column, value in bad:
        async with scoped_session(maker, owner) as session:
            cols = "camera_id, started_by" if column != "started_by" else "camera_id"
            vals = "'c1', 'owner'" if column != "started_by" else "'c1'"
            with pytest.raises(DBAPIError):
                await session.execute(
                    text(f"INSERT INTO app.door_talks ({cols}, {column}) VALUES ({vals}, {value})")
                )


async def test_nobody_but_the_owner_reads_or_writes_them(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    owner = await _owner(maker)
    repo = DoorTalkRepo(maker)
    cam = _cam()
    talk = await repo.create(owner, camera_id=cam, camera_name="Porch", started_by="owner")

    for ctx in [*NON_OWNERS, _jmolt(owner)]:
        assert await repo.get(ctx, talk.id) is None, ctx
        assert await repo.recent(ctx, camera_id=cam) == [], ctx
        with pytest.raises(DBAPIError):
            await repo.create(ctx, camera_id=cam, camera_name="Mine", started_by="owner")
        await repo.save_lines(ctx, talk.id, [Line("visitor", "planted")], taken_over=True)
        assert await repo.end_stale(ctx) == 0, ctx
        async with scoped_session(maker, ctx) as session:
            gone = await session.execute(text("DELETE FROM app.door_talks"))
            assert gone.rowcount == 0, ctx  # type: ignore[attr-defined]
    still = await repo.get(owner, talk.id)
    assert still is not None and still.lines == [] and still.state == "live"


async def test_retention_takes_old_ended_ones_and_their_recordings(
    admin: sqlalchemy.Engine,
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    owner = await _owner(maker)
    blobs = FsBlobStore(tmp_path)
    settings = MotionSettingsRepo(maker)
    repo = DoorTalkRepo(maker)
    cam = _cam()
    await settings.put(owner, cam, DetectionSettings(retention_days=2, history_days=2))

    async def talk(audio: bytes | None, *, ended: bool = True) -> tuple[str, str | None]:
        row = await repo.create(owner, camera_id=cam, camera_name="Porch", started_by="motion")
        sha = await blobs.put(audio) if audio is not None else None
        if ended:
            await repo.finish(
                owner,
                row.id,
                lines=[],
                reason="silence",
                summary="",
                taken_over=False,
                audio_sha256=sha,
                audio_s=1.0 if sha else None,
            )
        return row.id, sha

    old, old_sha = await talk(b"old-door-audio")
    fresh, fresh_sha = await talk(b"fresh-door-audio")
    live, _ = await talk(None, ended=False)
    _age(admin, [old, live], days=3)

    counts = await sweep_cameras(maker, blobs, owner, settings)
    assert counts["door_talks"] >= 1

    assert await repo.get(owner, old) is None
    assert await repo.get(owner, fresh) is not None and await repo.get(owner, live) is not None
    assert old_sha is not None and not await blobs.exists(old_sha)
    assert fresh_sha is not None and await blobs.exists(fresh_sha)
