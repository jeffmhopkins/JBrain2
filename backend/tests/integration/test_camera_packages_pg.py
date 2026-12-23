"""The camera_packages migration against real Postgres: package visits at a camera's door (W3g).

The mandatory RLS isolation test (CLAUDE.md rule 3): `app.camera_packages` is owner-only,
and jmolt, which runs as the owner, is refused too. Also what only SQL can prove: one open
visit per camera, a still or view that doesn't exist stored as none, the look's queue (claim,
expiry, a turn a crash left running), a closed row out of the open list, retention sparing a
visit's stills and sweeping old visits by the camera's settings, and the motion events'
`since` filter `camera_events` reads.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent.session import AgentSessionRepo
from jbrain.cameras.motion_rules import Box
from jbrain.cameras.motion_store import MotionEventRepo, MotionSettingsRepo, NewEvent
from jbrain.cameras.package_store import CHECK_EXPIRES_S, PackageRepo
from jbrain.cameras.retention import sweep_cameras
from jbrain.cameras.views import CameraViewRepo
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.images import GeneratedImageRepo
from jbrain.storage import FsBlobStore
from tests.conftest import docker_available
from tests.integration.test_camera_motion_pg import (  # noqa: F401
    _cam,
    _jmolt,
    _owner,
    _still,
    admin,
)
from tests.integration.test_growbot_rls import NON_OWNERS
from tests.integration.test_rls import _admin_url, _Cluster, _pg_cluster, database_url  # noqa: F401
from tests.integration.test_turn_attachments_rls import _owner_principal, maker  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

NOW = datetime(2026, 12, 23, 14, 0, tzinfo=UTC)


async def _visit(repo: PackageRepo, owner: SessionContext, cam: str, **kw: object):  # type: ignore[no-untyped-def]
    base: dict[str, object] = {
        "camera_id": cam,
        "camera_name": "Front door",
        "view_id": None,
        "before_image_id": None,
        "now": NOW,
    }
    return await repo.open_visit(owner, **{**base, **kw})  # type: ignore[arg-type]


async def test_one_open_visit_per_camera_and_its_life(maker: async_sessionmaker) -> None:  # noqa: F811
    owner = await _owner(maker)
    repo, views = PackageRepo(maker), CameraViewRepo(maker)
    cam, other = _cam(), _cam()
    door = await views.create(owner, cam, "Door", 50, 50, watch=True)
    made = await _visit(repo, owner, cam, view_id=door.id, before_image_id=str(uuid.uuid4()))
    assert made is not None and made.state == "visit" and made.view_id == door.id
    # A still that doesn't exist is stored as none rather than refused.
    assert made.before_image_id is None
    assert await _visit(repo, owner, cam) is None
    assert await _visit(repo, owner, other) is not None
    assert (await repo.visit_of(owner, cam)).id == made.id  # type: ignore[union-attr]

    await repo.seen(owner, made.id, NOW + timedelta(seconds=30))
    await repo.seen(owner, made.id, NOW + timedelta(seconds=10))  # Never moves back.
    got = await repo.get(owner, made.id)
    assert got is not None and got.last_seen_at == NOW + timedelta(seconds=30)

    await repo.update(
        owner, made.id, state="pending", box=Box(1, 2, 3, 4), checked_at=datetime.now(UTC)
    )
    got = await repo.get(owner, made.id)
    assert got is not None and got.box == {"x": 1, "y": 2, "w": 3, "h": 4}
    # No longer a visit: the camera may open the next one.
    assert await repo.visit_of(owner, cam) is None
    assert await _visit(repo, owner, cam) is not None

    claimed = await repo.claim_check(owner, now=datetime.now(UTC))
    assert claimed is not None and claimed.id == made.id and claimed.state == "running"
    assert await repo.claim_check(owner, now=datetime.now(UTC)) is None
    chat = await AgentSessionRepo(maker).create(
        owner, domain_scopes=[], title="Camera alerts", agent="jerv", origin="camera_alert"
    )
    told = datetime.now(UTC)
    await repo.finish_check(
        owner, made.id, state="left", session_id=chat.id, said="PACKAGE: box", told_at=told
    )
    got = await repo.get(owner, made.id)
    assert got is not None and got.state == "left" and got.alert_session_id == chat.id
    assert made.id in {r.id for r in await repo.open_rows(owner)}
    await repo.update(owner, made.id, closed_at=datetime.now(UTC))
    assert made.id not in {r.id for r in await repo.open_rows(owner)}
    assert [r.id for r in await repo.list(owner, camera_id=other)] != []
    assert await repo.get(owner, "nope") is None
    # A view deleted leaves the visit, with no view.
    await views.delete(owner, door.id)
    got = await repo.get(owner, made.id)
    assert got is not None and got.view_id is None


async def test_a_look_that_waits_or_is_left_running_fails(maker: async_sessionmaker) -> None:  # noqa: F811
    owner = await _owner(maker)
    repo = PackageRepo(maker)
    cam = _cam()
    now = datetime.now(UTC)
    late = await _visit(repo, owner, cam)
    assert late is not None
    await repo.update(
        owner, late.id, state="pending", checked_at=now - timedelta(seconds=CHECK_EXPIRES_S + 5)
    )
    stuck = await _visit(repo, owner, cam)
    assert stuck is not None
    await repo.update(owner, stuck.id, state="pending", checked_at=now)
    assert (await repo.claim_check(owner, now=now)).id == stuck.id  # type: ignore[union-attr]
    # This runner's own turn is left alone; then, past the wall clock, it is failed too.
    reaped = await repo.reap_checks(owner, now=now, running_for_s=60, skip=[stuck.id])
    assert [(r.id, r.reason) for r in reaped if r.id == late.id] == [(late.id, "expired")]
    assert (await repo.get(owner, late.id)).reason == "expired"  # type: ignore[union-attr]
    assert (await repo.get(owner, stuck.id)).state == "running"  # type: ignore[union-attr]
    await repo.reap_checks(owner, now=now + timedelta(seconds=120), running_for_s=60)
    got = await repo.get(owner, stuck.id)
    assert got is not None and (got.state, got.reason) == ("failed", "turn_lost")


async def test_nobody_but_the_owner_reads_or_writes_them(maker: async_sessionmaker) -> None:  # noqa: F811
    owner = await _owner(maker)
    repo = PackageRepo(maker)
    cam = _cam()
    made = await _visit(repo, owner, cam)
    assert made is not None
    for ctx in [*NON_OWNERS, _jmolt(owner)]:
        assert await repo.get(ctx, made.id) is None, ctx
        assert await repo.visit_of(ctx, cam) is None, ctx
        assert await repo.list(ctx) == [], ctx
        assert await repo.open_rows(ctx) == [], ctx
        assert await repo.claim_check(ctx, now=datetime.now(UTC)) is None, ctx
        assert await repo.reap_checks(ctx, now=datetime.now(UTC), running_for_s=0) == [], ctx
        with pytest.raises(DBAPIError):
            await _visit(repo, ctx, _cam())
        await repo.update(ctx, made.id, state="skipped", reason="taken over")
        await repo.seen(ctx, made.id, NOW + timedelta(hours=1))
        async with scoped_session(maker, ctx) as session:
            gone = await session.execute(text("DELETE FROM app.camera_packages"))
            assert gone.rowcount == 0, ctx  # type: ignore[attr-defined]
    still = await repo.get(owner, made.id)
    assert still is not None and still.state == "visit" and still.last_seen_at == NOW


async def test_retention_spares_a_visits_stills_and_sweeps_old_visits(
    maker: async_sessionmaker,  # noqa: F811
    admin: sqlalchemy.Engine,  # noqa: F811
    tmp_path,  # type: ignore[no-untyped-def]
) -> None:
    owner = await _owner(maker)
    blobs = FsBlobStore(tmp_path)
    repo, settings = PackageRepo(maker), MotionSettingsRepo(maker)
    cam = _cam()
    before, _ = await _still(maker, owner, blobs, cam, b"before-" + cam.encode())
    after, _ = await _still(maker, owner, blobs, cam, b"after-" + cam.encode())
    kept = await _visit(repo, owner, cam, before_image_id=before)
    assert kept is not None
    await repo.update(owner, kept.id, state="left", after_image_id=after)
    old = await _visit(repo, owner, cam)
    assert old is not None
    await repo.update(owner, old.id, state="none")
    with admin.begin() as conn:
        conn.execute(
            text(
                "UPDATE app.generated_images SET created_at = now() - interval '400 days'"
                " WHERE id = ANY(CAST(:ids AS uuid[]))"
            ),
            {"ids": [before, after]},
        )
        conn.execute(
            text(
                "UPDATE app.camera_packages SET created_at = now() - interval '30 days'"
                " WHERE id = ANY(CAST(:ids AS uuid[]))"
            ),
            {"ids": [kept.id, old.id]},
        )
    counts = await sweep_cameras(maker, blobs, owner, settings)
    assert counts["packages"] >= 1
    # The closed visit went; the one still followed stays, and so do its stills.
    assert await repo.get(owner, old.id) is None
    assert await repo.get(owner, kept.id) is not None
    async with scoped_session(maker, owner) as session:
        assert await GeneratedImageRepo().get(session, before) is not None
        assert await GeneratedImageRepo().get(session, after) is not None


async def test_motion_events_since(maker: async_sessionmaker) -> None:  # noqa: F811
    owner = await _owner(maker)
    events = MotionEventRepo(maker)
    cam = _cam()
    early = await events.record(
        owner, NewEvent(camera_id=cam, camera_name="Porch", source="stream", outcome="dropped")
    )
    late = await events.record(
        owner, NewEvent(camera_id=cam, camera_name="Porch", source="stream", outcome="wake")
    )
    async with scoped_session(maker, owner) as session:
        await session.execute(
            text("UPDATE app.camera_motion_events SET created_at = :t WHERE id = :i"),
            {"t": NOW - timedelta(hours=2), "i": early.id},
        )
        await session.execute(
            text("UPDATE app.camera_motion_events SET created_at = :t WHERE id = :i"),
            {"t": NOW, "i": late.id},
        )
    got = await events.list(owner, camera_id=cam, since=NOW - timedelta(hours=1))
    assert [e.id for e in got] == [late.id]
    window = await events.list(owner, camera_id=cam, since=NOW - timedelta(hours=3), before=NOW)
    assert [e.id for e in window] == [early.id]
