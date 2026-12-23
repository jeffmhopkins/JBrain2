"""Family-group view-scope firewall against real Postgres (JBrain360 M2a, 0067).

The third visibility path on the location firewall: two subjects in the same family
group may READ each other's fixes (`viewer_may_see`), enforced in Postgres RLS —
while writes stay subject-pinned and the group tables themselves are owner-only.
"""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.db.session import SessionContext, device_context, scoped_session
from jbrain.queue import SYSTEM_CTX
from tests.conftest import docker_available
from tests.integration.test_rls import OWNER, database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _device(maker: async_sessionmaker, name: str) -> tuple[str, str]:
    sid, pid = str(uuid.uuid4()), str(uuid.uuid4())
    async with scoped_session(maker, OWNER) as session:
        await session.execute(
            text("INSERT INTO app.subjects (id, display_name, kind) VALUES (:s, :n, 'device')"),
            {"s": sid, "n": name},
        )
        await session.execute(
            text(
                "INSERT INTO app.principals (id, kind, subject_id, key_hash)"
                " VALUES (:p, 'device_key', :s, :k)"
            ),
            {"p": pid, "s": sid, "k": uuid.uuid4().hex},
        )
    return pid, sid


async def _fix(maker: async_sessionmaker, ctx, *, sid: str, pid: str, when: datetime) -> None:
    async with scoped_session(maker, ctx) as session:
        await session.execute(
            text(
                "INSERT INTO app.location_fixes"
                " (subject_id, principal_id, captured_at, latitude, longitude)"
                " VALUES (:s, :p, :t, 40.0, -74.0)"
            ),
            {"s": sid, "p": pid, "t": when},
        )


async def _group(maker: async_sessionmaker, name: str, members: list[str]) -> str:
    async with scoped_session(maker, OWNER) as session:
        gid = (
            await session.execute(
                text("INSERT INTO app.family_group (name) VALUES (:n) RETURNING id"), {"n": name}
            )
        ).scalar()
        for sid in members:
            await session.execute(
                text("INSERT INTO app.view_scope (group_id, member_subject_id) VALUES (:g, :s)"),
                {"g": str(gid), "s": sid},
            )
    return str(gid)


async def _count(maker: async_sessionmaker, ctx, sql: str, args: dict) -> int:
    async with scoped_session(maker, ctx) as session:
        return (await session.execute(text(sql), args)).scalar() or 0


async def test_group_members_read_each_others_fixes_non_members_cannot(
    maker: async_sessionmaker,
) -> None:
    pid_a, sid_a = await _device(maker, "A")
    pid_b, sid_b = await _device(maker, "B")
    pid_c, sid_c = await _device(maker, "C")
    when = datetime(2026, 6, 5, 12, 0, tzinfo=UTC)
    await _fix(maker, device_context(pid_a, sid_a), sid=sid_a, pid=pid_a, when=when)
    await _fix(maker, device_context(pid_b, sid_b), sid=sid_b, pid=pid_b, when=when)
    await _fix(maker, device_context(pid_c, sid_c), sid=sid_c, pid=pid_c, when=when)

    see_b = "SELECT count(*) FROM app.location_fixes WHERE subject_id = :b"
    see_a = "SELECT count(*) FROM app.location_fixes WHERE subject_id = :a"
    see_c = "SELECT count(*) FROM app.location_fixes WHERE subject_id = :c"

    # Before any group, A sees only its own subject.
    assert await _count(maker, device_context(pid_a, sid_a), see_b, {"b": sid_b}) == 0

    await _group(maker, "family", [sid_a, sid_b])

    # A and B now read each other; C (not a member) reads neither and is unseen by A.
    assert await _count(maker, device_context(pid_a, sid_a), see_b, {"b": sid_b}) == 1
    assert await _count(maker, device_context(pid_b, sid_b), see_a, {"a": sid_a}) == 1
    assert await _count(maker, device_context(pid_c, sid_c), see_b, {"b": sid_b}) == 0
    assert await _count(maker, device_context(pid_a, sid_a), see_c, {"c": sid_c}) == 0


async def test_view_scope_is_read_only_writes_stay_subject_pinned(
    maker: async_sessionmaker,
) -> None:
    pid_a, sid_a = await _device(maker, "A")
    _, sid_b = await _device(maker, "B")
    await _group(maker, "family", [sid_a, sid_b])
    # Even as a group member, A cannot forge a fix for B — WITH CHECK is unchanged.
    with pytest.raises(ProgrammingError):
        await _fix(
            maker,
            device_context(pid_a, sid_a),
            sid=sid_b,
            pid=pid_a,
            when=datetime(2026, 6, 6, 9, 0, tzinfo=UTC),
        )


async def test_family_group_and_view_scope_are_owner_only(maker: async_sessionmaker) -> None:
    pid_a, sid_a = await _device(maker, "A")
    gid = await _group(maker, "family", [sid_a])

    # Full owner sees the group + membership.
    assert (
        await _count(
            maker, OWNER, "SELECT count(*) FROM app.family_group WHERE id = :g", {"g": gid}
        )
        == 1
    )
    assert (
        await _count(
            maker, OWNER, "SELECT count(*) FROM app.view_scope WHERE group_id = :g", {"g": gid}
        )
        == 1
    )

    # A device sees zero group / membership rows (the rows feed viewer_may_see via
    # SECURITY DEFINER, never a direct device read)...
    dev = device_context(pid_a, sid_a)
    assert await _count(maker, dev, "SELECT count(*) FROM app.family_group", {}) == 0
    assert await _count(maker, dev, "SELECT count(*) FROM app.view_scope", {}) == 0

    # ...and cannot create a group (WITH CHECK: is_full_owner only).
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, dev) as session:
            await session.execute(text("INSERT INTO app.family_group (name) VALUES ('sneaky')"))


# --- What the retired family map left in the database ------------------------
#
# No code reads or writes these any more, but the functions and policies are live until the
# migration that drops them, so they stay pinned here until then.

NARROWED_OWNER = SessionContext(
    principal_id=str(uuid.uuid4()),
    principal_kind="owner",
    domain_scopes=("location",),
    owner_scoped=True,
)
# The debug console's context: a full owner with no explicit scopes.
DEBUG_CONSOLE = SessionContext(principal_id="debug-console", principal_kind="owner")
# A narrowed agent session holding some other domain: view_scope is location-firewalled,
# so the helpers must not hand it family membership either.
NARROWED_NO_LOCATION = SessionContext(
    principal_id=str(uuid.uuid4()),
    principal_kind="owner",
    domain_scopes=("health",),
    owner_scoped=True,
)


async def _scalar(maker: async_sessionmaker, ctx: SessionContext, sql: str, **args: str) -> Any:
    async with scoped_session(maker, ctx) as session:
        return (await session.execute(text(sql), args)).scalar()


async def _ids(maker: async_sessionmaker, ctx: SessionContext, viewer: str) -> set[str]:
    async with scoped_session(maker, ctx) as session:
        rows = await session.execute(
            text("SELECT subject_id::text FROM app.visible_subjects(:v)"), {"v": viewer}
        )
        return set(rows.scalars().all())


async def test_a_member_cannot_ask_on_another_viewers_behalf(maker: async_sessionmaker) -> None:
    pid_a, sid_a = await _device(maker, "Alice")
    _, sid_b = await _device(maker, "Bob")
    _, sid_c = await _device(maker, "Carol")
    _, sid_d = await _device(maker, "Dan")
    await _group(maker, "fam", [sid_a, sid_b])
    await _group(maker, "fam", [sid_c, sid_d])
    alice = device_context(pid_a, sid_a)
    may = "SELECT app.viewer_may_see(:v, :t)"

    # As herself: unchanged.
    assert await _scalar(maker, alice, may, v=sid_a, t=sid_b) is True
    assert await _ids(maker, alice, sid_a) == {sid_a, sid_b}
    # As Carol, whose family she is not in: no answer and no roster (was true / names).
    assert await _scalar(maker, alice, may, v=sid_c, t=sid_d) is False
    assert await _ids(maker, alice, sid_c) == set()
    # A session with no subject at all (the old empty ctx) gets nothing either.
    assert await _scalar(maker, SessionContext(), may, v=sid_a, t=sid_b) is False
    assert await _ids(maker, SessionContext(), sid_a) == set()
    # A NULL viewer is false, never NULL (the function is not STRICT).
    assert await _scalar(maker, alice, "SELECT app.viewer_may_see(NULL, :t)", t=sid_b) is False


async def test_a_narrowed_owner_without_location_learns_nothing(
    maker: async_sessionmaker,
) -> None:
    _, sid_a = await _device(maker, "Alice")
    _, sid_b = await _device(maker, "Bob")
    await _group(maker, "fam", [sid_a, sid_b])
    may = "SELECT app.viewer_may_see(:v, :t)"

    assert await _scalar(maker, NARROWED_NO_LOCATION, may, v=sid_a, t=sid_b) is False
    assert await _ids(maker, NARROWED_NO_LOCATION, sid_a) == set()


async def test_owner_sessions_still_ask_about_anyone(maker: async_sessionmaker) -> None:
    _, sid_a = await _device(maker, "Alice")
    _, sid_b = await _device(maker, "Bob")
    _, sid_c = await _device(maker, "Carol")
    await _group(maker, "fam", [sid_a, sid_b])
    may = "SELECT app.viewer_may_see(:v, :t)"

    for ctx in (OWNER, SYSTEM_CTX, NARROWED_OWNER, DEBUG_CONSOLE):
        assert await _scalar(maker, ctx, may, v=sid_a, t=sid_b) is True
        assert await _scalar(maker, ctx, may, v=sid_a, t=sid_c) is False
        assert await _ids(maker, ctx, sid_b) == {sid_a, sid_b}


async def test_a_device_sees_only_its_own_push_token(maker: async_sessionmaker) -> None:
    pid_a, sid_a = await _device(maker, "Alice")
    pid_b, sid_b = await _device(maker, "Bob")
    for pid, sid in ((pid_a, sid_a), (pid_b, sid_b)):
        async with scoped_session(maker, device_context(pid, sid)) as session:
            await session.execute(
                text(
                    "INSERT INTO app.fcm_token (principal_id, subject_id, token)"
                    " VALUES (cast(:p AS uuid), cast(:s AS uuid), :t)"
                ),
                {"p": pid, "s": sid, "t": f"tok-{pid}"},
            )
    async with scoped_session(maker, device_context(pid_a, sid_a)) as session:
        rows = (await session.execute(text("SELECT token FROM app.fcm_token"))).scalars().all()
    assert rows == [f"tok-{pid_a}"]


async def test_device_cannot_register_under_another_principal(maker: async_sessionmaker) -> None:
    pid_a, sid_a = await _device(maker, "Alice")
    pid_b, sid_b = await _device(maker, "Bob")
    # Alice's session trying to write a row owned by Bob — WITH CHECK rejects it.
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, device_context(pid_a, sid_a)) as session:
            await session.execute(
                text(
                    "INSERT INTO app.fcm_token (principal_id, subject_id, token)"
                    " VALUES (cast(:p AS uuid), cast(:s AS uuid), :t)"
                ),
                {"p": pid_b, "s": sid_b, "t": f"forged-{pid_a}"},
            )


async def test_a_device_audits_only_a_subject_it_may_see(maker: async_sessionmaker) -> None:
    pid_a, sid_a = await _device(maker, "Alice")
    pid_b, sid_b = await _device(maker, "Bob")
    pid_c, sid_c = await _device(maker, "Carol")
    await _group(maker, "fam", [sid_a, sid_b])
    alice = device_context(pid_a, sid_a)
    insert = text(
        "INSERT INTO app.view_audit (viewer_principal_id, viewer_subject_id, target_subject_id,"
        " path) VALUES (:p, :v, :t, 'history')"
    )
    async with scoped_session(maker, alice) as session:
        await session.execute(insert, {"p": pid_a, "v": sid_a, "t": sid_b})
    # The viewer and the viewed read the row; a third device doesn't.
    count = "SELECT count(*) FROM app.view_audit WHERE target_subject_id = cast(:t AS uuid)"
    for pid, sid, seen in ((pid_a, sid_a, 1), (pid_b, sid_b, 1), (pid_c, sid_c, 0)):
        assert await _scalar(maker, device_context(pid, sid), count, t=sid_b) == seen
    # A stranger as the target, or someone else as the viewer: refused.
    for viewer, target in ((sid_a, sid_c), (sid_b, sid_a)):
        with pytest.raises(ProgrammingError):
            async with scoped_session(maker, alice) as session:
                await session.execute(insert, {"p": pid_a, "v": viewer, "t": target})


async def test_a_device_cannot_share_a_place(maker: async_sessionmaker) -> None:
    pid, sid = await _device(maker, "Alice")
    async with scoped_session(maker, OWNER) as session:
        eid = await session.scalar(
            text(
                "INSERT INTO app.entities (id, kind, canonical_name, domain_code)"
                " VALUES (gen_random_uuid(), 'Place', 'Clinic', 'location') RETURNING id::text"
            )
        )
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, device_context(pid, sid)) as session:
            await session.execute(
                text("INSERT INTO app.place_share (place_entity_id) VALUES (cast(:e AS uuid))"),
                {"e": eid},
            )
