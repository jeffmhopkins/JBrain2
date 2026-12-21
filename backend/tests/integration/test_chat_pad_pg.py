"""Migration 0323 against real Postgres: `chat_pad_files` is owner-only (the mandatory RLS
isolation test, rule 3), only a file's text and time take an UPDATE, a write replaces in place
and stays inside the pad's limits, one chat's files are not another's, and a chat's deletion
takes its pad."""

from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.agent.jmolt_night import jmolt_run_context
from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.pad import (
    DESK_MAX_CHAT_HISTORY_BYTES,
    JERV_SCOPE,
    MAX_CHAT_HISTORY_BYTES,
    MAX_FILES,
    MAX_HISTORY_BYTES,
    MAX_VERSIONS,
    OWNER_SCOPE,
    PadError,
    PadRepo,
    builder_scope,
    helper_scope,
)
from tests.conftest import docker_available
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

NON_OWNER = SessionContext(principal_kind="capability_token", domain_scopes=("general",))


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    m = async_sessionmaker(engine, expire_on_commit=False)
    await service.rotate_owner_key(SqlAuthRepo(m))
    yield m
    async with scoped_session(m, SessionContext(principal_kind="owner")) as s:
        await s.execute(text("DELETE FROM app.chat_pad_versions"))
        await s.execute(text("DELETE FROM app.chat_pad_files"))
    await engine.dispose()


async def _owner(maker: async_sessionmaker) -> SessionContext:
    async with scoped_session(maker, SessionContext(principal_kind="owner")) as s:
        pid = (
            await s.execute(
                text("SELECT id FROM app.principals WHERE kind = 'owner' AND revoked_at IS NULL")
            )
        ).scalar()
    return SessionContext(principal_id=str(pid), principal_kind="owner")


async def _chat(maker: async_sessionmaker, owner: SessionContext) -> Any:
    async with scoped_session(maker, owner) as s:
        return (
            await s.execute(
                text(
                    "INSERT INTO app.agent_sessions (id, principal_id, domain_scopes)"
                    " VALUES (gen_random_uuid(), CAST(:pid AS uuid), ARRAY['general'])"
                    " RETURNING id"
                ),
                {"pid": owner.principal_id},
            )
        ).scalar()


async def test_a_file_is_written_replaced_listed_and_kept_to_its_chat(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    chat, other = await _chat(maker, owner), await _chat(maker, owner)
    repo = PadRepo()
    async with scoped_session(maker, owner) as s:
        await repo.put(s, chat, "video.html", "one\ntwo\n", scope=JERV_SCOPE)
        await repo.put(s, chat, "video.html", "one\ntwo\nthree", scope=JERV_SCOPE)
        await repo.put(s, chat, "notes.md", "n", scope=JERV_SCOPE)
    async with scoped_session(maker, owner) as s:
        assert await repo.get(s, chat, "video.html", scope=JERV_SCOPE) == "one\ntwo\nthree"
        entries = await repo.list(s, chat, scope=JERV_SCOPE)
        assert [(e.name, e.lines, e.size) for e in entries] == [
            ("notes.md", 1, 1),
            ("video.html", 3, 13),
        ]
        assert await repo.all(s, chat, scope=JERV_SCOPE) == {
            "notes.md": "n",
            "video.html": "one\ntwo\nthree",
        }
        assert await repo.get(s, other, "video.html", scope=JERV_SCOPE) is None
        assert await repo.list(s, other, scope=JERV_SCOPE) == []


async def test_the_pad_is_owner_only(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    chat = await _chat(maker, owner)
    repo = PadRepo()
    async with scoped_session(maker, owner) as s:
        await repo.put(s, chat, "a.md", "secret", scope=JERV_SCOPE)
    async with scoped_session(maker, NON_OWNER) as s:
        assert (await s.execute(text("SELECT count(*) FROM app.chat_pad_files"))).scalar() == 0
        assert await repo.get(s, chat, "a.md", scope=JERV_SCOPE) is None
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, NON_OWNER) as s:
            await repo.put(s, chat, "b.md", "x", scope=JERV_SCOPE)
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, owner) as s:
            await s.execute(text("UPDATE app.chat_pad_files SET agent_session_id = NULL"))


async def test_the_pad_holds_a_bounded_number_of_files_and_only_plain_names(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    chat = await _chat(maker, owner)
    repo = PadRepo()
    async with scoped_session(maker, owner) as s:
        for i in range(MAX_FILES):
            await repo.put(s, chat, f"f{i}.txt", "x", scope=JERV_SCOPE)
    with pytest.raises(PadError, match="most it may"):
        async with scoped_session(maker, owner) as s:
            await repo.put(s, chat, "one-more.txt", "x", scope=JERV_SCOPE)
    async with scoped_session(maker, owner) as s:
        await repo.put(s, chat, "f0.txt", "replaced", scope=JERV_SCOPE)
        assert await repo.get(s, chat, "f0.txt", scope=JERV_SCOPE) == "replaced"
    # The name rule holds in the table too, not only in the repo.
    with pytest.raises(DBAPIError):
        async with scoped_session(maker, owner) as s:
            await s.execute(
                text(
                    "INSERT INTO app.chat_pad_files (agent_session_id, name, content)"
                    " VALUES (:chat, '../x', 'x')"
                ),
                {"chat": chat},
            )


async def test_a_chats_deletion_takes_its_pad(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    chat = await _chat(maker, owner)
    async with scoped_session(maker, owner) as s:
        await PadRepo().put(s, chat, "a.md", "x", scope=JERV_SCOPE)
        await s.execute(text("DELETE FROM app.agent_sessions WHERE id = :id"), {"id": chat})
    async with scoped_session(maker, owner) as s:
        assert (await s.execute(text("SELECT count(*) FROM app.chat_pad_files"))).scalar() == 0


async def test_each_save_is_a_numbered_version_and_only_the_last_are_kept(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    chat = await _chat(maker, owner)
    repo = PadRepo()
    async with scoped_session(maker, owner) as s:
        assert await repo.put(s, chat, "a.md", "one", scope=JERV_SCOPE) == 1
        assert (
            await repo.put(s, chat, "a.md", "two", "pad_edit, 1 change(s)", scope=JERV_SCOPE) == 2
        )
        # Unchanged text is no new version.
        assert await repo.put(s, chat, "a.md", "two", scope=JERV_SCOPE) == 2
    async with scoped_session(maker, owner) as s:
        assert await repo.get_version(s, chat, "a.md", 1, scope=JERV_SCOPE) == "one"
        history = await repo.history(s, chat, "a.md", scope=JERV_SCOPE)
        assert [(e.version, e.note) for e in history] == [(2, "pad_edit, 1 change(s)"), (1, "")]
        assert (await repo.list(s, chat, scope=JERV_SCOPE))[0].version == 2
        for i in range(MAX_VERSIONS + 3):
            await repo.put(s, chat, "a.md", f"v{i}", scope=JERV_SCOPE)
    async with scoped_session(maker, owner) as s:
        kept = [e.version for e in await repo.history(s, chat, "a.md", scope=JERV_SCOPE)]
        assert len(kept) == MAX_VERSIONS and kept[0] == MAX_VERSIONS + 5
        assert await repo.get_version(s, chat, "a.md", 1, scope=JERV_SCOPE) is None
    async with scoped_session(maker, NON_OWNER) as s:
        assert (await s.execute(text("SELECT count(*) FROM app.chat_pad_versions"))).scalar() == 0
        assert await repo.get_version(s, chat, "a.md", MAX_VERSIONS + 5, scope=JERV_SCOPE) is None
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, NON_OWNER) as s:
            await s.execute(
                text(
                    "INSERT INTO app.chat_pad_versions (agent_session_id, name, version, content)"
                    " VALUES (:chat, 'b.md', 1, 'x')"
                ),
                {"chat": chat},
            )
    async with scoped_session(maker, owner) as s:
        await s.execute(text("DELETE FROM app.agent_sessions WHERE id = :id"), {"id": chat})
    async with scoped_session(maker, owner) as s:
        assert (await s.execute(text("SELECT count(*) FROM app.chat_pad_versions"))).scalar() == 0


async def test_jmolts_context_can_neither_read_nor_write_the_pad(maker: async_sessionmaker) -> None:
    """jmolt runs as the owner (0178), so only the restrictive policy keeps its context off
    every chat's pad, for the files and their versions both."""
    owner = await _owner(maker)
    chat = await _chat(maker, owner)
    repo = PadRepo()
    async with scoped_session(maker, owner) as s:
        await repo.put(s, chat, "a.md", "secret", scope=JERV_SCOPE)
    jmolt = jmolt_run_context(str(owner.principal_id))
    async with scoped_session(maker, jmolt) as s:
        for table in ("chat_pad_files", "chat_pad_versions"):
            assert (await s.execute(text(f"SELECT count(*) FROM app.{table}"))).scalar() == 0
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, jmolt) as s:
            await repo.put(s, chat, "b.md", "x", scope=JERV_SCOPE)


async def test_a_file_can_be_deleted_with_its_versions_and_versions_is_reserved(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    chat = await _chat(maker, owner)
    repo = PadRepo()
    async with scoped_session(maker, owner) as s:
        await repo.put(s, chat, "a.md", "one", scope=JERV_SCOPE)
        await repo.put(s, chat, "a.md", "two", scope=JERV_SCOPE)
    async with scoped_session(maker, owner) as s:
        assert await repo.delete(s, chat, "a.md", scope=JERV_SCOPE) is True
        assert await repo.delete(s, chat, "a.md", scope=JERV_SCOPE) is False
        assert await repo.history(s, chat, "a.md", scope=JERV_SCOPE) == []
    with pytest.raises(DBAPIError):
        async with scoped_session(maker, owner) as s:
            await s.execute(
                text(
                    "INSERT INTO app.chat_pad_files (agent_session_id, name, content)"
                    " VALUES (:c, 'versions', 'x')"
                ),
                {"c": chat},
            )


async def test_history_is_trimmed_by_bytes_but_keeps_the_newest(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    chat = await _chat(maker, owner)
    repo = PadRepo()
    size = 900_000
    async with scoped_session(maker, owner) as s:
        for i in range(10):
            await repo.put(s, chat, "big.txt", str(i) * size, scope=JERV_SCOPE)
        kept = await repo.history(s, chat, "big.txt", scope=JERV_SCOPE)
    assert kept[0].version == 10
    assert sum(e.size for e in kept) <= MAX_HISTORY_BYTES
    assert len(kept) == MAX_HISTORY_BYTES // size


async def test_history_across_the_chat_is_trimmed_oldest_first(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    chat = await _chat(maker, owner)
    repo = PadRepo()
    size = 900_000
    for f in range(5):
        async with scoped_session(maker, owner) as s:
            for i in range(6):
                await repo.put(s, chat, f"f{f}.txt", str(i) * size, scope=JERV_SCOPE)
    async with scoped_session(maker, owner) as s:
        kept = [await repo.history(s, chat, f"f{f}.txt", scope=JERV_SCOPE) for f in range(5)]
        total = sum(e.size for history in kept for e in history)
        newest = [history[0].version for history in kept]
        first = await repo.history(s, chat, "f0.txt", scope=JERV_SCOPE)
    assert total <= MAX_CHAT_HISTORY_BYTES and newest == [6] * 5
    # The oldest file's early versions went first.
    assert min(e.version for e in first) > 1


async def test_a_save_built_on_an_old_version_is_refused(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    chat = await _chat(maker, owner)
    repo = PadRepo()
    async with scoped_session(maker, owner) as s:
        await repo.put(s, chat, "a.md", "one", scope=JERV_SCOPE)
        await repo.put(s, chat, "a.md", "two", scope=JERV_SCOPE)
    with pytest.raises(PadError, match="is at version 2"):
        async with scoped_session(maker, owner) as s:
            await repo.put(s, chat, "a.md", "from v1", expect=1, scope=JERV_SCOPE)
    with pytest.raises(PadError, match="was deleted"):
        async with scoped_session(maker, owner) as s:
            await repo.put(s, chat, "gone.md", "x", expect=3, scope=JERV_SCOPE)
    async with scoped_session(maker, owner) as s:
        assert await repo.put(s, chat, "a.md", "three", expect=2, scope=JERV_SCOPE) == 3


async def test_the_desk_holds_authored_files_a_helper_reaches_only_there(
    maker: async_sessionmaker,
) -> None:
    """Migration 0332: a desk file's name passes the table's check, who saved each file and
    version is kept, and a helper's scope reaches only the desk and only its own versions."""
    owner = await _owner(maker)
    chat = await _chat(maker, owner)
    repo = PadRepo()
    a, b = helper_scope("a"), helper_scope("b")
    async with scoped_session(maker, owner) as s:
        await repo.put(s, chat, "mine.md", "jerv's own", scope=JERV_SCOPE)
        await repo.put(s, chat, "desk/brief.md", "one", scope=JERV_SCOPE)
        await repo.put(s, chat, "desk/brief.md", "two", scope=JERV_SCOPE)
        await repo.put(s, chat, "desk/a.csv", "x,1", scope=a)
    async with scoped_session(maker, owner) as s:
        assert [e.name for e in await repo.list(s, chat, scope=a)] == [
            "desk/a.csv",
            "desk/brief.md",
        ]
        assert await repo.get(s, chat, "mine.md", scope=a) is None
        assert await repo.get(s, chat, "desk/brief.md", scope=a) == "two"
        # jerv's earlier draft of what it shared is not a helper's to read back.
        assert await repo.get_version(s, chat, "desk/brief.md", 1, scope=a) is None
        assert await repo.history(s, chat, "desk/brief.md", scope=a) == []
        assert await repo.writers(s, chat, "desk/a.csv", scope=JERV_SCOPE) == {"helper:a"}
        assert await repo.writers(s, chat, "desk/brief.md", scope=JERV_SCOPE) == {"jerv"}
        assert [e.author for e in await repo.history(s, chat, "desk/a.csv", scope=a)] == [
            "helper:a"
        ]
    with pytest.raises(PadError, match="only they change it"):
        async with scoped_session(maker, owner) as s:
            await repo.put(s, chat, "desk/a.csv", "y,2", scope=b)
    with pytest.raises(PadError, match="saves only on the desk"):
        async with scoped_session(maker, owner) as s:
            await repo.put(s, chat, "mine.md", "over", scope=a)
    async with scoped_session(maker, owner) as s:
        assert await repo.delete(s, chat, "desk/a.csv", scope=b) is False
        assert await repo.set_author(s, chat, "desk/a.csv", "helper:b", scope=b) is False
        assert await repo.set_author(s, chat, "desk/a.csv", "helper:b", scope=JERV_SCOPE)
        await repo.put(s, chat, "desk/a.csv", "y,2", scope=b)
        assert await repo.delete(s, chat, "desk/a.csv", scope=a) is False
        # Handed over, it keeps a's versions, so b may change it but not wipe them with it.
        assert await repo.delete(s, chat, "desk/a.csv", scope=b) is False
        await repo.put(s, chat, "desk/page.html", "<p>b</p>", scope=builder_scope("b"))
        assert await repo.delete(s, chat, "desk/page.html", scope=builder_scope("b")) is True
        assert await repo.delete(s, chat, "desk/a.csv", scope=JERV_SCOPE) is True
    # The one folder a name may have; any other stays refused by the table itself.
    with pytest.raises(DBAPIError):
        async with scoped_session(maker, owner) as s:
            await s.execute(
                text(
                    "INSERT INTO app.chat_pad_files (agent_session_id, name, content)"
                    " VALUES (:chat, 'other/x', 'x')"
                ),
                {"chat": chat},
            )


async def test_the_desk_is_owner_only_like_the_rest_of_the_pad(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    chat = await _chat(maker, owner)
    async with scoped_session(maker, owner) as s:
        await PadRepo().put(s, chat, "desk/a.csv", "secret", scope=helper_scope("a"))
    async with scoped_session(maker, NON_OWNER) as s:
        assert await PadRepo().get(s, chat, "desk/a.csv", scope=OWNER_SCOPE) is None
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, NON_OWNER) as s:
            await PadRepo().put(s, chat, "desk/b.csv", "x", scope=helper_scope("a"))


async def test_the_desks_history_is_trimmed_apart_from_jervs(maker: async_sessionmaker) -> None:
    """A busy desk trims its own history, never the versions of jerv's own files."""
    owner = await _owner(maker)
    chat = await _chat(maker, owner)
    repo = PadRepo()
    size = 900_000
    async with scoped_session(maker, owner) as s:
        for i in range(3):
            await repo.put(s, chat, "mine.txt", str(i) * size, scope=JERV_SCOPE)
    for f in range(3):
        async with scoped_session(maker, owner) as s:
            for i in range(5):
                await repo.put(s, chat, f"desk/d{f}.txt", str(i) * size, scope=JERV_SCOPE)
    async with scoped_session(maker, owner) as s:
        desk = [await repo.history(s, chat, f"desk/d{f}.txt", scope=JERV_SCOPE) for f in range(3)]
        mine = await repo.history(s, chat, "mine.txt", scope=JERV_SCOPE)
    assert sum(e.size for h in desk for e in h) <= DESK_MAX_CHAT_HISTORY_BYTES
    assert [e.version for e in mine] == [3, 2, 1]
