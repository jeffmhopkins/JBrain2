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
    MAX_CHAT_HISTORY_BYTES,
    MAX_FILES,
    MAX_HISTORY_BYTES,
    MAX_VERSIONS,
    PadError,
    PadRepo,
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
        await repo.put(s, chat, "video.html", "one\ntwo\n")
        await repo.put(s, chat, "video.html", "one\ntwo\nthree")
        await repo.put(s, chat, "notes.md", "n")
    async with scoped_session(maker, owner) as s:
        assert await repo.get(s, chat, "video.html") == "one\ntwo\nthree"
        entries = await repo.list(s, chat)
        assert [(e.name, e.lines, e.size) for e in entries] == [
            ("notes.md", 1, 1),
            ("video.html", 3, 13),
        ]
        assert await repo.all(s, chat) == {"notes.md": "n", "video.html": "one\ntwo\nthree"}
        assert await repo.get(s, other, "video.html") is None
        assert await repo.list(s, other) == []


async def test_the_pad_is_owner_only(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    chat = await _chat(maker, owner)
    repo = PadRepo()
    async with scoped_session(maker, owner) as s:
        await repo.put(s, chat, "a.md", "secret")
    async with scoped_session(maker, NON_OWNER) as s:
        assert (await s.execute(text("SELECT count(*) FROM app.chat_pad_files"))).scalar() == 0
        assert await repo.get(s, chat, "a.md") is None
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, NON_OWNER) as s:
            await repo.put(s, chat, "b.md", "x")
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
            await repo.put(s, chat, f"f{i}.txt", "x")
    with pytest.raises(PadError, match="most it may"):
        async with scoped_session(maker, owner) as s:
            await repo.put(s, chat, "one-more.txt", "x")
    async with scoped_session(maker, owner) as s:
        await repo.put(s, chat, "f0.txt", "replaced")
        assert await repo.get(s, chat, "f0.txt") == "replaced"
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
        await PadRepo().put(s, chat, "a.md", "x")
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
        assert await repo.put(s, chat, "a.md", "one") == 1
        assert await repo.put(s, chat, "a.md", "two", "pad_edit, 1 change(s)") == 2
        # Unchanged text is no new version.
        assert await repo.put(s, chat, "a.md", "two") == 2
    async with scoped_session(maker, owner) as s:
        assert await repo.get_version(s, chat, "a.md", 1) == "one"
        history = await repo.history(s, chat, "a.md")
        assert [(e.version, e.note) for e in history] == [(2, "pad_edit, 1 change(s)"), (1, "")]
        assert (await repo.list(s, chat))[0].version == 2
        for i in range(MAX_VERSIONS + 3):
            await repo.put(s, chat, "a.md", f"v{i}")
    async with scoped_session(maker, owner) as s:
        kept = [e.version for e in await repo.history(s, chat, "a.md")]
        assert len(kept) == MAX_VERSIONS and kept[0] == MAX_VERSIONS + 5
        assert await repo.get_version(s, chat, "a.md", 1) is None
    async with scoped_session(maker, NON_OWNER) as s:
        assert (await s.execute(text("SELECT count(*) FROM app.chat_pad_versions"))).scalar() == 0
        assert await repo.get_version(s, chat, "a.md", MAX_VERSIONS + 5) is None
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
        await repo.put(s, chat, "a.md", "secret")
    jmolt = jmolt_run_context(str(owner.principal_id))
    async with scoped_session(maker, jmolt) as s:
        for table in ("chat_pad_files", "chat_pad_versions"):
            assert (await s.execute(text(f"SELECT count(*) FROM app.{table}"))).scalar() == 0
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, jmolt) as s:
            await repo.put(s, chat, "b.md", "x")


async def test_a_file_can_be_deleted_with_its_versions_and_versions_is_reserved(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    chat = await _chat(maker, owner)
    repo = PadRepo()
    async with scoped_session(maker, owner) as s:
        await repo.put(s, chat, "a.md", "one")
        await repo.put(s, chat, "a.md", "two")
    async with scoped_session(maker, owner) as s:
        assert await repo.delete(s, chat, "a.md") is True
        assert await repo.delete(s, chat, "a.md") is False
        assert await repo.history(s, chat, "a.md") == []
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
            await repo.put(s, chat, "big.txt", str(i) * size)
        kept = await repo.history(s, chat, "big.txt")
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
                await repo.put(s, chat, f"f{f}.txt", str(i) * size)
    async with scoped_session(maker, owner) as s:
        kept = [await repo.history(s, chat, f"f{f}.txt") for f in range(5)]
        total = sum(e.size for history in kept for e in history)
        newest = [history[0].version for history in kept]
        first = await repo.history(s, chat, "f0.txt")
    assert total <= MAX_CHAT_HISTORY_BYTES and newest == [6] * 5
    # The oldest file's early versions went first.
    assert min(e.version for e in first) > 1


async def test_a_save_built_on_an_old_version_is_refused(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    chat = await _chat(maker, owner)
    repo = PadRepo()
    async with scoped_session(maker, owner) as s:
        await repo.put(s, chat, "a.md", "one")
        await repo.put(s, chat, "a.md", "two")
    with pytest.raises(PadError, match="is at version 2"):
        async with scoped_session(maker, owner) as s:
            await repo.put(s, chat, "a.md", "from v1", expect=1)
    with pytest.raises(PadError, match="was deleted"):
        async with scoped_session(maker, owner) as s:
            await repo.put(s, chat, "gone.md", "x", expect=3)
    async with scoped_session(maker, owner) as s:
        assert await repo.put(s, chat, "a.md", "three", expect=2) == 3
