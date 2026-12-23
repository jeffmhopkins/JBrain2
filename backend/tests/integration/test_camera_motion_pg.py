"""Migration 0362 against real Postgres: motion settings, zones and motion events.

The mandatory RLS isolation test (CLAUDE.md rule 3): all three tables are owner-only, and
jmolt, which runs as the owner, is refused too. Also what only SQL can prove: a zone only on
its own camera's view and gone with it, the (created_at, id) cursor on events and on the
camera log, the day counts in the owner's zone, the wake queue's claim, expiry and
crash sweep, the 'motion' actor, the Camera alerts chat's origin, and the retention sweep
(events, dropped stills, the camera log, stills, the kept ones spared, no unlinked still
left behind, and a failed unlink retried on the next pass).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent.session import AgentSessionRepo
from jbrain.cameras.activity import ActivityEntry, CameraActivityRepo
from jbrain.cameras.motion_rules import Box, DetectionSettings, IgnoreRule, WatchRule
from jbrain.cameras.motion_store import (
    MotionEventRepo,
    MotionSettingsRepo,
    NewEvent,
    ZoneError,
    ZoneRepo,
    hash_token,
)
from jbrain.cameras.retention import sweep_cameras
from jbrain.cameras.views import CameraViewRepo
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.images import GeneratedImageRepo
from jbrain.storage import FsBlobStore
from tests.conftest import docker_available
from tests.integration.test_growbot_rls import NON_OWNERS
from tests.integration.test_rls import _admin_url, _Cluster, _pg_cluster, database_url  # noqa: F401
from tests.integration.test_turn_attachments_rls import _owner_principal, maker  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

TABLES = ("camera_motion_settings", "camera_zones", "camera_motion_events")
GROUND = [[0, 50], [100, 50], [100, 100], [0, 100]]


async def _owner(maker: async_sessionmaker) -> SessionContext:  # noqa: F811
    return SessionContext(principal_id=await _owner_principal(maker), principal_kind="owner")


def _jmolt(owner: SessionContext) -> SessionContext:
    return SessionContext(
        principal_id=owner.principal_id, principal_kind="owner", auth_context="jmolt"
    )


def _cam() -> str:
    return uuid.uuid4().hex[:12]


def _event(cam: str, outcome: str = "dropped", **kw: object) -> NewEvent:
    return NewEvent(camera_id=cam, camera_name="Porch", source="webhook", outcome=outcome, **kw)  # type: ignore[arg-type]


def _age(admin: sqlalchemy.Engine, table: str, ids: list[str], days: float) -> None:
    # As the superuser: jbrain_app has no UPDATE on every table (generated_images), and
    # backdating is test setup, not a path the app takes.
    with admin.begin() as conn:
        conn.execute(
            text(
                f"UPDATE app.{table} SET created_at = now() - make_interval(secs => :s)"
                " WHERE id = ANY(CAST(:ids AS uuid[]))"
            ),
            {"s": days * 86400, "ids": ids},
        )


async def _all_unlinked(
    events: MotionEventRepo, owner: SessionContext, made: list[tuple[str, str]]
) -> bool:
    for event_id, _ in made:
        row = await events.get(owner, event_id)
        if row is None or row.image_id is not None:
            return False
    return True


@pytest.fixture
def admin(_pg_cluster: _Cluster, database_url: str) -> Iterator[sqlalchemy.Engine]:  # noqa: F811
    dbname = database_url.rsplit("/", 1)[1]
    engine = sqlalchemy.create_engine(_admin_url(_pg_cluster, dbname, driver="psycopg"))
    yield engine
    engine.dispose()


async def _still(
    maker: async_sessionmaker,  # noqa: F811
    owner: SessionContext,
    blobs: FsBlobStore,
    cam: str,
    data: bytes,
) -> tuple[str, str]:
    sha = await blobs.put(data)
    async with scoped_session(maker, owner) as session:
        row = await GeneratedImageRepo().insert(
            session,
            blob_sha256=sha,
            kind="generate",
            model="thingino",
            prompt="still from camera Porch",
            source_sha256=None,
            width=64,
            height=36,
            steps=0,
            seed=0,
            provenance="camera",
            camera_id=cam,
        )
        return str(row.id), sha


async def test_settings_and_the_webhook_hash(maker: async_sessionmaker) -> None:  # noqa: F811
    owner = await _owner(maker)
    repo = MotionSettingsRepo(maker)
    cam, other = _cam(), _cam()
    assert await repo.get(owner, cam) == DetectionSettings()
    on = DetectionSettings(enabled=True, sensitivity=80, repeat_s=0)
    await repo.put(owner, cam, on)
    assert await repo.get(owner, cam) == on
    await repo.set_webhook_hash(owner, cam, hash_token("t"))
    await repo.set_webhook_hash(owner, other, hash_token("u"))
    assert await repo.webhook_hash(owner, cam) == hash_token("t")
    # Setting the hash keeps the settings, and the settings keep the hash.
    assert await repo.get(owner, cam) == on
    await repo.put(owner, cam, DetectionSettings(enabled=False))
    assert await repo.webhook_hash(owner, cam) == hash_token("t")
    assert (await repo.all(owner))[other] == DetectionSettings()
    # Junk that the model no longer reads is the defaults, not a failure.
    async with scoped_session(maker, owner) as session:
        await session.execute(
            text(
                "UPDATE app.camera_motion_settings SET settings = '{\"sensitivity\": 900}'"
                " WHERE camera_id = :c"
            ),
            {"c": cam},
        )
    assert await repo.get(owner, cam) == DetectionSettings()
    # Only a sha-256 hex fits the column: a raw token can't be stored by mistake.
    with pytest.raises(DBAPIError):
        await repo.set_webhook_hash(owner, cam, "plain-token")
    await repo.forget_cameras(owner, [cam])
    assert other not in await repo.all(owner) and await repo.webhook_hash(owner, cam)


async def test_zones_belong_to_their_cameras_view(maker: async_sessionmaker) -> None:  # noqa: F811
    owner = await _owner(maker)
    views, zones = CameraViewRepo(maker), ZoneRepo(maker)
    cam, other = _cam(), _cam()
    gate = await views.create(owner, cam, "Gate", 50, 50, watch=True)
    theirs = await views.create(owner, other, "Gate", 50, 50)
    path = await zones.create(owner, cam, gate.id, "Path", "watch", GROUND, WatchRule())
    assert path.view_id == gate.id and path.points[0] == (0, 50)
    street = await zones.create(
        owner, cam, gate.id, "Street", "ignore", [[0, 0], [50, 0], [50, 20]], IgnoreRule()
    )
    with pytest.raises(ZoneError, match="already"):
        await zones.create(owner, cam, gate.id, "path", "watch", GROUND, WatchRule())
    with pytest.raises(ZoneError, match="no such view"):
        await zones.create(owner, cam, theirs.id, "Path", "watch", GROUND, WatchRule())
    with pytest.raises(ZoneError, match="no such view"):
        await zones.create(owner, cam, "nope", "Path", "watch", GROUND, WatchRule())
    with pytest.raises(ZoneError, match="corners"):
        await zones.create(owner, cam, gate.id, "Bad", "watch", [[0, 0], [1, 1]], WatchRule())
    assert [z.name for z in await zones.list(owner, cam)] == ["Path", "Street"]
    assert await zones.list(owner, cam, theirs.id) == []

    moved = await zones.update(
        owner, path.id, name="Path & gate", rule=WatchRule(classes=["person"], min_dwell_s=2)
    )
    assert moved is not None and moved.name == "Path & gate"
    assert isinstance(moved.rule, WatchRule) and moved.rule.min_dwell_s == 2
    with pytest.raises(ZoneError, match="watch rule"):
        await zones.update(owner, path.id, rule=IgnoreRule())
    with pytest.raises(ZoneError, match="already"):
        await zones.update(owner, street.id, name="PATH & GATE")
    assert await zones.update(owner, str(uuid.uuid4()), name="x") is None
    assert await zones.update(owner, "nope", name="x") is None
    assert await zones.delete(owner, street.id) and not await zones.delete(owner, street.id)
    assert not await zones.delete(owner, "nope")

    # An event keeps its zone's name when the zone goes; a view's delete takes its zones.
    events = MotionEventRepo(maker)
    ev = await events.record(owner, _event(cam, "wake", zone_id=path.id, zone_name="Path"))
    assert ev.zone_id == path.id
    await views.delete(owner, gate.id)
    assert await zones.list(owner, cam) == []
    kept = await events.get(owner, ev.id)
    assert kept is not None and kept.zone_id is None and kept.zone_name == "Path"


async def test_events_page_count_and_queue(
    maker: async_sessionmaker,  # noqa: F811
    admin: sqlalchemy.Engine,
) -> None:
    owner = await _owner(maker)
    repo = MotionEventRepo(maker)
    cam = _cam()
    a = await repo.record(owner, _event(cam, reason="ignore_zone"))
    b = await repo.record(
        owner,
        _event(cam, "wake", zone_name="Path", classes=("person", "package"), confidence=0.9,
               box=Box(1, 2, 3, 4), quiet=True, alert_state="pending",
               zone_id=str(uuid.uuid4()), image_id=str(uuid.uuid4())),
    )  # fmt: skip
    c = await repo.record(owner, _event(cam, "logged", reason="repeat"))
    assert b.classes == ("person", "package") and b.box == {"x": 1, "y": 2, "w": 3, "h": 4}
    # A zone or still that doesn't exist is stored as none rather than refused.
    assert b.zone_id is None and b.image_id is None and b.quiet
    # Three rows in one instant: the cursor still pages through them all.
    async with scoped_session(maker, owner) as session:
        await session.execute(
            text("UPDATE app.camera_motion_events SET created_at = :t WHERE camera_id = :c"),
            {"t": datetime(2026, 12, 22, 12, 0, tzinfo=UTC), "c": cam},
        )
    first = await repo.list(owner, camera_id=cam, limit=2)
    rest = await repo.list(
        owner, camera_id=cam, before=first[-1].created_at, before_id=first[-1].id, limit=2
    )
    assert sorted(e.id for e in first + rest) == sorted([a.id, b.id, c.id])
    assert len(rest) == 1
    assert await repo.list(owner, camera_id=cam, before=first[-1].created_at) == []
    assert [e.id for e in await repo.list(owner, camera_id=cam, outcome="wake")] == [b.id]
    alerts = await repo.list(owner, camera_id=cam, outcomes=("wake", "logged"))
    assert sorted(e.id for e in alerts) == sorted([b.id, c.id])
    assert await repo.get(owner, "nope") is None

    noon = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
    counts = await repo.daily_counts(
        owner, tz="America/New_York", since=noon - timedelta(days=1), camera_id=cam
    )
    assert {(d.day, d.outcome, d.reason, d.count) for d in counts} == {
        ("2026-12-22", "dropped", "ignore_zone", 1),
        ("2026-12-22", "wake", "", 1),
        ("2026-12-22", "logged", "repeat", 1),
    }
    assert await repo.woken_since(owner, cam, noon) == 1
    assert await repo.woken_since(owner, cam, noon + timedelta(seconds=1)) == 0

    # The queue: a wake claimed once, then finished; an old one is never claimed, and the
    # sweep expires it, owing the owner its line unless it fell in quiet hours.
    async with scoped_session(maker, owner) as session:
        await session.execute(
            text("UPDATE app.camera_motion_events SET created_at = now() WHERE id = :i"),
            {"i": b.id},
        )
    stale = await repo.record(owner, _event(cam, "wake", alert_state="pending"))
    hushed = await repo.record(owner, _event(cam, "wake", alert_state="pending", quiet=True))
    _age(admin, "camera_motion_events", [stale.id, hushed.id], days=1)
    now = datetime.now(UTC)
    claimed = await repo.claim_wake(owner, now=now)
    assert claimed is not None and claimed.id == b.id and claimed.alert_state == "running"
    assert await repo.claim_wake(owner, now=now) is None
    owed = await repo.reap_wakes(owner, now=now, running_for_s=900, skip=[b.id])
    assert stale.id in {e.id for e in owed} and hushed.id not in {e.id for e in owed}
    for gone in (stale, hushed):
        expired = await repo.get(owner, gone.id)
        assert expired is not None and expired.alert_state == "expired"
    # A turn this process still holds is left alone; one a crash left running is failed,
    # counted from its claim rather than its motion.
    later = now + timedelta(seconds=901)
    held = await repo.reap_wakes(owner, now=later, running_for_s=900, skip=[b.id])
    soon = await repo.reap_wakes(owner, now=now + timedelta(seconds=5), running_for_s=900)
    assert b.id not in {e.id for e in held + soon}
    crashed = await repo.reap_wakes(owner, now=later, running_for_s=900)
    assert b.id in {e.id for e in crashed}
    failed = await repo.get(owner, b.id)
    assert failed is not None and failed.alert_state == "failed"
    await repo.finish_alert(
        owner, b.id, state="sent", session_id=str(uuid.uuid4()), said="x" * 2000
    )
    done = await repo.get(owner, b.id)
    assert done is not None and done.alert_state == "sent" and done.alert_session_id is None
    assert len(done.jerv_said) == 1000

    zone = str(uuid.uuid4())
    async with scoped_session(maker, owner) as session:
        await session.execute(
            text(
                "UPDATE app.camera_motion_events SET zone_id = NULL, outcome = 'notify'"
                " WHERE id = :i"
            ),
            {"i": c.id},
        )
    assert zone not in await repo.last_alerts(owner, cam, noon - timedelta(days=1))
    assert await repo.clear_today(owner, cam, noon - timedelta(days=1)) >= 3


async def test_last_alerts_by_zone(maker: async_sessionmaker) -> None:  # noqa: F811
    owner = await _owner(maker)
    views, zones, repo = CameraViewRepo(maker), ZoneRepo(maker), MotionEventRepo(maker)
    cam = _cam()
    view = await views.create(owner, cam, "Gate", 50, 50, watch=True)
    path = await zones.create(owner, cam, view.id, "Path", "watch", GROUND, WatchRule())
    await repo.record(owner, _event(cam, "wake", zone_id=path.id))
    await repo.record(owner, _event(cam, "logged", zone_id=path.id))
    last = await repo.last_alerts(owner, cam, datetime.now(UTC) - timedelta(minutes=5))
    assert list(last) == [path.id]
    assert await repo.last_alerts(owner, cam, datetime.now(UTC) + timedelta(minutes=5)) == {}


async def test_the_camera_log_pages_on_time_and_id_and_takes_the_motion_actor(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    owner = await _owner(maker)
    log = CameraActivityRepo(maker)
    cam = _cam()
    for actor in ("jerv", "owner", "motion", "follow"):
        await log.record(
            owner,
            ActivityEntry(camera_id=cam, camera_name="Porch", kind="move", actor=actor),  # type: ignore[arg-type]
        )
    await log.record(
        owner, ActivityEntry(camera_id=cam, camera_name="Porch", kind="look", actor="owner")
    )
    async with scoped_session(maker, owner) as session:
        await session.execute(
            text("UPDATE app.camera_activity SET created_at = :t WHERE camera_id = :c"),
            {"t": datetime(2026, 12, 22, 12, 0, tzinfo=UTC), "c": cam},
        )
    page = await log.list(owner, camera_id=cam, limit=3)
    rest = await log.list(
        owner, camera_id=cam, before=page[-1].created_at, before_id=page[-1].id, limit=3
    )
    assert len(page) == 3 and len(rest) == 2
    assert {r.id for r in page} | {r.id for r in rest} == {r.id for r in page + rest}
    moves = await log.list(owner, camera_id=cam, kind="move")
    assert sorted(r.actor for r in moves) == ["follow", "jerv", "motion", "owner"]
    async with scoped_session(maker, owner) as session:
        with pytest.raises(DBAPIError):
            await session.execute(
                text(
                    "INSERT INTO app.camera_activity (camera_id, kind, actor)"
                    " VALUES (:c, 'move', 'someone')"
                ),
                {"c": cam},
            )


async def test_retention_sweeps_by_each_cameras_settings(
    admin: sqlalchemy.Engine,
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    owner = await _owner(maker)
    blobs = FsBlobStore(tmp_path)
    settings, events, log = (
        MotionSettingsRepo(maker),
        MotionEventRepo(maker),
        CameraActivityRepo(maker),
    )
    short, unknown = _cam(), _cam()
    await settings.put(owner, short, DetectionSettings(retention_days=2, history_days=2))

    old_event = await events.record(owner, _event(short, "logged"))
    fresh_event = await events.record(owner, _event(short, "logged"))
    unknown_event = await events.record(owner, _event(unknown, "logged"))
    _age(admin, "camera_motion_events", [old_event.id, unknown_event.id], days=3)

    dropped_still, dropped_sha = await _still(maker, owner, blobs, short, b"dropped-still")
    dropped = await events.record(owner, _event(short, image_id=dropped_still))
    _age(admin, "camera_motion_events", [dropped.id], days=0.5)
    logged_still, _ = await _still(maker, owner, blobs, short, b"logged-still")
    held = await events.record(owner, _event(short, "logged", image_id=logged_still))
    _age(admin, "camera_motion_events", [held.id], days=0.5)
    old_dropped_still, old_dropped_sha = await _still(maker, owner, blobs, short, b"old-drop")
    old_dropped = await events.record(owner, _event(short, image_id=old_dropped_still))
    _age(admin, "camera_motion_events", [old_dropped.id], days=0.5)
    async with scoped_session(maker, owner) as session:
        await session.execute(
            text(
                "UPDATE app.camera_motion_events SET created_at = now() - interval '25 hours'"
                " WHERE id = :i"
            ),
            {"i": old_dropped.id},
        )

    old_look, old_sha = await _still(maker, owner, blobs, short, b"old-look")
    kept_look, _ = await _still(maker, owner, blobs, short, b"kept-look")
    new_look, _ = await _still(maker, owner, blobs, short, b"new-look")
    other_look, _ = await _still(maker, owner, blobs, unknown, b"unknown-look")
    _age(admin, "generated_images", [old_look, kept_look, other_look], days=5)
    chat = (await AgentSessionRepo(maker).create(owner, domain_scopes=[], title="x")).id
    async with scoped_session(maker, owner) as session:
        await session.execute(
            text(
                "INSERT INTO app.artifact_labels (id, session_id, domain_code, artifact_key, kept)"
                " VALUES (gen_random_uuid(), CAST(:s AS uuid), 'general', :k, true)"
            ),
            {"s": chat, "k": f"img:{kept_look}"},
        )

    old_move = await log.record(
        owner, ActivityEntry(camera_id=short, camera_name="Porch", kind="move", actor="jerv")
    )
    new_move = await log.record(
        owner, ActivityEntry(camera_id=short, camera_name="Porch", kind="move", actor="jerv")
    )
    _age(admin, "camera_activity", [old_move], days=3)

    counts = await sweep_cameras(maker, blobs, owner, settings)
    assert counts["events"] >= 1 and counts["activity"] >= 1 and counts["stills"] >= 2

    ids = {e.id for e in await events.list(owner, camera_id=short, limit=200)}
    assert old_event.id not in ids and fresh_event.id in ids and dropped.id in ids
    assert await events.get(owner, unknown_event.id) is not None  # default: 7 days
    # Dropped motion's still went after a day; a fresher one and a logged one stay.
    gone = await events.get(owner, old_dropped.id)
    assert gone is not None and gone.image_id is None
    left = await events.get(owner, dropped.id)
    assert left is not None and left.image_id == dropped_still
    async with scoped_session(maker, owner) as session:
        images = GeneratedImageRepo()
        assert await images.get(session, old_dropped_still) is None
        assert await images.get(session, dropped_still) is not None
        assert await images.get(session, logged_still) is not None
        assert await images.get(session, old_look) is None
        assert await images.get(session, kept_look) is not None
        assert await images.get(session, new_look) is not None
        assert await images.get(session, other_look) is not None  # default: 30 days
    assert not await blobs.exists(old_sha) and not await blobs.exists(old_dropped_sha)
    assert await blobs.exists(dropped_sha)
    moves = {r.id for r in await log.list(owner, camera_id=short)}
    assert old_move not in moves and new_move in moves


async def test_nobody_but_the_owner_reads_or_writes_them(maker: async_sessionmaker) -> None:  # noqa: F811
    owner = await _owner(maker)
    settings, zones, events = MotionSettingsRepo(maker), ZoneRepo(maker), MotionEventRepo(maker)
    views = CameraViewRepo(maker)
    cam = _cam()
    await settings.put(owner, cam, DetectionSettings(enabled=True))
    await settings.set_webhook_hash(owner, cam, hash_token("t"))
    view = await views.create(owner, cam, "Gate", 50, 50, watch=True)
    zone = await zones.create(owner, cam, view.id, "Path", "watch", GROUND, WatchRule())
    event = await events.record(owner, _event(cam, "wake", alert_state="pending"))

    for ctx in [*NON_OWNERS, _jmolt(owner)]:
        assert await settings.get(ctx, cam) == DetectionSettings(), ctx
        assert await settings.webhook_hash(ctx, cam) is None, ctx
        assert await settings.all(ctx) == {}, ctx
        assert await zones.list(ctx, cam) == [], ctx
        assert await events.list(ctx, camera_id=cam) == [], ctx
        assert await events.get(ctx, event.id) is None, ctx
        assert await events.claim_wake(ctx, now=datetime.now(UTC)) is None, ctx
        assert await events.reap_wakes(ctx, now=datetime.now(UTC), running_for_s=0) == [], ctx
        with pytest.raises(DBAPIError):
            await settings.put(ctx, _cam(), DetectionSettings())
        with pytest.raises(DBAPIError):
            await events.record(ctx, _event(cam))
        with pytest.raises(ZoneError):
            # The view itself is out of sight, so the zone has nowhere to go.
            await zones.create(ctx, cam, view.id, "Mine", "watch", GROUND, WatchRule())
        async with scoped_session(maker, ctx) as session:
            with pytest.raises(DBAPIError):
                await session.execute(
                    text(
                        "INSERT INTO app.camera_zones (camera_id, view_id, name, kind, points)"
                        " VALUES (:c, CAST(:v AS uuid), 'Mine', 'watch', '[]'::jsonb)"
                    ),
                    {"c": cam, "v": view.id},
                )
        assert await zones.update(ctx, zone.id, name="Taken") is None, ctx
        assert await zones.delete(ctx, zone.id) is False, ctx
        async with scoped_session(maker, ctx) as session:
            for table in TABLES:
                gone = await session.execute(text(f"DELETE FROM app.{table}"))
                assert gone.rowcount == 0, (table, ctx)  # type: ignore[attr-defined]
                changed = await session.execute(text(f"UPDATE app.{table} SET camera_id = 'x'"))
                assert changed.rowcount == 0, (table, ctx)  # type: ignore[attr-defined]
    assert await settings.webhook_hash(owner, cam) == hash_token("t")
    assert [z.name for z in await zones.list(owner, cam)] == ["Path"]
    still = await events.get(owner, event.id)
    assert still is not None and still.alert_state == "pending"


async def test_the_camera_alerts_chat_has_its_own_origin(maker: async_sessionmaker) -> None:  # noqa: F811
    owner = await _owner(maker)
    sessions = AgentSessionRepo(maker)
    made = await sessions.create(
        owner,
        domain_scopes=[],
        title="Camera alerts",
        agent="jerv",
        origin="camera_alert",
        searchable=True,
    )
    got = await sessions.get(owner, made.id)
    # Its own origin, and so no chat can find or message it.
    assert got is not None and got.origin == "camera_alert" and not got.searchable
    with pytest.raises(DBAPIError):
        await sessions.create(owner, domain_scopes=[], title="x", origin="something_else")


async def test_retention_leaves_no_unlinked_still_behind(
    admin: sqlalchemy.Engine,
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jbrain.cameras import retention

    owner = await _owner(maker)
    blobs = FsBlobStore(tmp_path)
    settings, events = MotionSettingsRepo(maker), MotionEventRepo(maker)
    cam = _cam()
    await settings.put(owner, cam, DetectionSettings(retention_days=90, history_days=90))
    made = []
    for i in range(2):
        image, _ = await _still(maker, owner, blobs, cam, f"drop-{cam}-{i}".encode())
        event = await events.record(owner, _event(cam, image_id=image))
        _age(admin, "camera_motion_events", [event.id], days=2 + i)
        made.append((event.id, image))
    monkeypatch.setattr(retention, "STILLS_PER_PASS", 1)
    for _ in range(10):
        await sweep_cameras(maker, blobs, owner, settings)
        async with scoped_session(maker, owner) as session:
            for event_id, image in made:
                row = await events.get(owner, event_id)
                assert row is not None
                # Unlinked means gone in the same pass, never left for its history time.
                if row.image_id is None:
                    assert await GeneratedImageRepo().get(session, image) is None
        if await _all_unlinked(events, owner, made):
            break
    assert await _all_unlinked(events, owner, made)


async def test_a_failed_unlink_is_retried_on_the_next_pass(
    admin: sqlalchemy.Engine,
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jbrain import blob_refs

    owner = await _owner(maker)
    blobs = FsBlobStore(tmp_path)
    settings = MotionSettingsRepo(maker)
    cam = _cam()
    await settings.put(owner, cam, DetectionSettings(history_days=1))
    old, sha = await _still(maker, owner, blobs, cam, f"old-{cam}".encode())
    _age(admin, "generated_images", [old], days=3)

    async def broken(*_a: object, **_kw: object) -> list[str]:
        raise OSError("disk went away")

    real = blob_refs.free_unreferenced
    monkeypatch.setattr(blob_refs, "free_unreferenced", broken)
    with pytest.raises(OSError):
        await sweep_cameras(maker, blobs, owner, settings)
    async with scoped_session(maker, owner) as session:
        assert await GeneratedImageRepo().get(session, old) is None  # the row went
        owed = (
            await session.execute(
                text("SELECT value::text FROM app.settings WHERE key = 'camera_blobs_to_free'")
            )
        ).scalar_one()
    assert sha in owed and await blobs.exists(sha)  # and its file is still owed
    monkeypatch.setattr(blob_refs, "free_unreferenced", real)
    counts = await sweep_cameras(maker, blobs, owner, settings)
    assert counts["blobs"] >= 1 and not await blobs.exists(sha)
    async with scoped_session(maker, owner) as session:
        owed = (
            await session.execute(
                text("SELECT value::text FROM app.settings WHERE key = 'camera_blobs_to_free'")
            )
        ).scalar_one()
    assert sha not in owed


async def test_an_event_may_be_heard_and_nothing_else_new(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    owner = await _owner(maker)
    events = MotionEventRepo(maker)
    heard = await events.record(
        owner,
        NewEvent(
            camera_id=_cam(),
            camera_name="Front door",
            source="sound",
            outcome="wake",
            classes=("knock",),
            confidence=0.3,
        ),
    )
    assert heard.source == "sound" and tuple(heard.classes) == ("knock",)
    with pytest.raises(DBAPIError):
        await events.record(
            owner,
            NewEvent(camera_id=_cam(), camera_name="x", source="radio", outcome="logged"),  # type: ignore[arg-type]
        )
