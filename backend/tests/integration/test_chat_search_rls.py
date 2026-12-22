"""Migration 0338 against real Postgres: which past chats a search may read is the database's
decision (docs/archive/CHAT_SEARCH_PLAN.md S1).

A search runs under `chat_search_context`, a non-owner, empty-scope principal pinned to one ask.
Every row of the plan's "Which chats can be searched" table is proved here with the switch FORCED
on, so a bug that sets the flag wrongly still finds nothing; so is every state an ask can be in.
"""

from __future__ import annotations

import importlib.util
import json
import re
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.agent import chat_search
from jbrain.agent.chat_search_asks import ChatSearchAsks
from jbrain.agent.session import AgentSessionRepo, NotSearchable
from jbrain.agent.transcript_store import AgentTranscript
from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.db.session import SessionContext, chat_search_context, scoped_session
from jbrain.tasks.repo import TaskRepo, TaskRunRepo
from tests.conftest import docker_available
from tests.integration.test_rls import OWNER, database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

SUBJECT = "00000000-0000-0000-0000-0000000000aa"


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
async def owner(maker: async_sessionmaker) -> SessionContext:
    # The database is shared by this module, so each test starts from no chats.
    await service.rotate_owner_key(SqlAuthRepo(maker))
    async with scoped_session(maker, OWNER) as s:
        await s.execute(text("DELETE FROM app.agent_sessions"))
        pid = (
            await s.execute(
                text(
                    "SELECT id FROM app.principals WHERE kind = 'owner'"
                    " ORDER BY created_at DESC LIMIT 1"
                )
            )
        ).scalar_one()
    return SessionContext(principal_id=str(pid), principal_kind="owner")


async def _chat(
    maker: async_sessionmaker,
    owner: SessionContext,
    title: str,
    *turns: str,
    force: dict[str, object] | None = None,
) -> str:
    """A searchable jerv chat from the app, with `force` written straight to its row."""
    made = await AgentSessionRepo(maker).create(
        owner, domain_scopes=["general"], title=title, agent="jerv", origin="pwa", searchable=True
    )
    store = AgentTranscript(maker)
    for i in range(0, len(turns), 2):
        await store.record_exchange(
            owner,
            session_id=made.id,
            run_id=None,
            user_text=turns[i],
            assistant_text=turns[i + 1] if i + 1 < len(turns) else "ok",
            tools=[{"id": "t", "name": "web_search", "ok": True, "result": "zebracorn"}],
            reasoning="zebracorn",
        )
    for column, value in (force or {}).items():
        async with scoped_session(maker, owner) as s:
            await s.execute(
                text(f"UPDATE app.agent_sessions SET {column} = :v WHERE id = CAST(:id AS uuid)"),
                {"v": value, "id": made.id},
            )
    return made.id


async def _ask(
    maker: async_sessionmaker,
    owner: SessionContext,
    session_id: str,
    answer: str | None = "chat",
    *,
    claimed: bool = False,
    answered: timedelta = timedelta(0),
    ended: bool = False,
) -> str:
    ask = str(uuid.uuid4())
    async with scoped_session(maker, owner) as s:
        await s.execute(
            text(
                "INSERT INTO app.chat_search_asks"
                " (id, session_id, words, answer, answered_at, claimed_run_id, ended_at)"
                " VALUES (CAST(:id AS uuid), CAST(:sid AS uuid), 'porch', CAST(:answer AS text),"
                "  CASE WHEN CAST(:answer AS text) IS NULL THEN NULL"
                "       ELSE now() - CAST(:ago AS interval) END,"
                "  CASE WHEN :claimed THEN gen_random_uuid() END,"
                "  CASE WHEN :ended THEN now() END)"
            ),
            {
                "id": ask,
                "sid": session_id,
                "answer": answer,
                "ago": answered,
                "claimed": claimed,
                "ended": ended,
            },
        )
    return ask


async def _seen(maker: async_sessionmaker, ask: str) -> set[str]:
    """The chats an ask can read, checked to be the same through the sessions and the turns."""
    async with scoped_session(maker, chat_search_context(ask)) as s:
        chats = {str(r) for (r,) in await s.execute(text("SELECT id FROM app.agent_sessions"))}
        turns = {
            str(r)
            for (r,) in await s.execute(text("SELECT DISTINCT session_id FROM app.agent_turns"))
        }
    assert turns <= chats
    return turns


async def test_only_the_owners_searchable_jerv_chats_are_readable(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    """The whole table, with the switch forced on for every chat that must stay out."""
    here = await _chat(maker, owner, "asking", "search my past chats")
    app = await _chat(maker, owner, "porch", "sage gray")
    panel = await _chat(maker, owner, "panel", "sage", force={"origin": "panel"})
    task = await _chat(maker, owner, "News", "sage", force={"origin": "task"})
    archived = await _chat(maker, owner, "old", "sage", force={"status": "archived"})
    bare = await _chat(maker, owner, "no scopes", "sage", force={"domain_scopes": []})
    out = {
        "barred": {"searchable": False},
        # A game chat and a note conversation leave `origin` empty.
        "game or note": {"origin": None},
        "debug": {"origin": "debug"},
        "tool review": {"origin": "tool_review"},
        "task as full brain": {"origin": "task", "agent": "curator"},
        "task read wider": {"origin": "task", "domain_scopes": ["general", "health"]},
        "full brain": {"agent": "curator"},
        "archivist": {"agent": "archivist"},
        "teacher": {"agent": "teacher"},
        "dave": {"agent": "minecraft_dave"},
        "wider scope": {"domain_scopes": ["general", "health"]},
        "subject": {"subject_ids": [uuid.UUID(SUBJECT)]},
        "helper": {"parent_session_id": uuid.UUID(app), "depth": 1},
        "depth alone": {"depth": 1},
    }
    for title, force in out.items():
        await _chat(maker, owner, title, "sage", force=force)
    ask = await _ask(maker, owner, here)
    assert await _seen(maker, ask) == {app, panel, task, archived, bare}


async def test_the_app_and_the_database_agree_on_who_is_eligible(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here = await _chat(maker, owner, "asking", "hi")
    forces: list[dict[str, object]] = [
        {},
        {"origin": "panel"},
        {"origin": "task"},
        {"origin": None},
        {"origin": "debug"},
        {"agent": "curator"},
        {"domain_scopes": []},
        {"domain_scopes": ["finance"]},
        {"subject_ids": [uuid.UUID(SUBJECT)]},
        {"depth": 1},
    ]
    made = [await _chat(maker, owner, f"c{i}", "x", force=f) for i, f in enumerate(forces)]
    seen = await _seen(maker, await _ask(maker, owner, here))
    repo = AgentSessionRepo(maker)
    for sid, force in zip(made, forces, strict=True):
        info = await repo.get(owner, sid)
        assert info is not None and info.searchable
        assert info.search_eligible == (sid in seen), force


async def test_only_a_live_ask_reads_anything(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here = await _chat(maker, owner, "asking", "hi")
    past = await _chat(maker, owner, "porch", "sage gray")
    minute = timedelta(minutes=1)
    dead = [
        "",  # no pin
        "not-a-uuid",
        str(uuid.uuid4()),
        await _ask(maker, owner, here, None),
        await _ask(maker, owner, here, "no"),
        await _ask(maker, owner, here, "no", claimed=True),
        await _ask(maker, owner, here, "chat", ended=True),
        await _ask(maker, owner, here, "once"),
        await _ask(maker, owner, here, "once", claimed=True, ended=True),
        await _ask(maker, owner, here, "once", claimed=True, answered=timedelta(minutes=61)),
    ]
    for ask in dead:
        assert await _seen(maker, ask) == set(), ask
    assert await _seen(maker, await _ask(maker, owner, here, "chat")) == {past}
    assert await _seen(
        maker, await _ask(maker, owner, here, "chat", answered=30 * 24 * 60 * minute)
    ) == {past}
    once = await _ask(maker, owner, here, "once", claimed=True, answered=59 * minute)
    assert await _seen(maker, once) == {past}


async def test_barring_and_deleting_work_at_once(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here = await _chat(maker, owner, "asking", "hi")
    a = await _chat(maker, owner, "a", "sage")
    b = await _chat(maker, owner, "b", "sage")
    ask = await _ask(maker, owner, here)
    repo = AgentSessionRepo(maker)
    await repo.set_searchable(owner, a, False)
    assert await _seen(maker, ask) == {b}
    await repo.set_searchable(owner, a, True)
    await repo.delete(owner, b)
    assert await _seen(maker, ask) == {a}
    # The asking chat's own deletion ends its approval.
    await repo.delete(owner, here)
    assert await _seen(maker, ask) == set()


async def test_a_wider_scope_takes_a_chat_out_until_the_owner_puts_it_back(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    repo = AgentSessionRepo(maker)
    sid = await _chat(maker, owner, "a", "sage")
    await repo.set_scopes(owner, sid, ["general", "location"])
    info = await repo.get(owner, sid)
    assert info is not None and not info.searchable
    with pytest.raises(NotSearchable):
        await repo.set_searchable(owner, sid, True)
    await repo.set_scopes(owner, sid, ["general"])
    info = await repo.get(owner, sid)
    assert info is not None and not info.searchable and info.search_eligible
    await repo.set_searchable(owner, sid, True)
    info = await repo.get(owner, sid)
    assert info is not None and info.searchable
    # A chat that is gone is not an error, as renaming one is not.
    await repo.set_searchable(owner, str(uuid.uuid4()), True)


async def test_a_search_writes_nothing(maker: async_sessionmaker, owner: SessionContext) -> None:
    here = await _chat(maker, owner, "asking", "hi")
    past = await _chat(maker, owner, "porch", "sage gray")
    ask = await _ask(maker, owner, here)
    for sql in (
        "UPDATE app.agent_sessions SET title = 'x'",
        "UPDATE app.chat_search_asks SET ended_at = now()",
        "DELETE FROM app.agent_sessions",
        "DELETE FROM app.chat_search_asks",
    ):
        async with scoped_session(maker, chat_search_context(ask)) as s:
            done = await s.execute(text(sql + " RETURNING 1"))
            assert done.all() == [], sql
    for sql in (
        f"INSERT INTO app.agent_turns (id, session_id, role, content)"
        f" VALUES (gen_random_uuid(), '{past}', 'user', 'x')",
        f"INSERT INTO app.chat_search_asks (session_id, words) VALUES ('{here}', 'x')",
    ):
        with pytest.raises(DBAPIError, match="row-level security|may not search"):
            async with scoped_session(maker, chat_search_context(ask)) as s:
                await s.execute(text(sql))


async def test_a_search_reads_no_other_table(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here = await _chat(maker, owner, "asking", "hi")
    await _chat(maker, owner, "porch", "sage gray")
    ask = await _ask(maker, owner, here)
    async with scoped_session(maker, chat_search_context(ask)) as s:
        # Every policy that names this context, whatever its table holds in this test.
        named = {
            r
            for (r,) in await s.execute(
                text("SELECT tablename FROM pg_policies WHERE qual LIKE '%chat_search''%'")
            )
        }
        open_to_all = {
            r
            for (r,) in await s.execute(
                text("SELECT tablename FROM pg_policies WHERE schemaname = 'app' AND qual = 'true'")
            )
        }
        tables = [
            r
            for (r,) in await s.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'app' ORDER BY 1")
            )
        ]
        visible = set()
        for table in tables:
            allowed = await s.execute(
                text("SELECT has_table_privilege(:t, 'SELECT')"), {"t": f"app.{table}"}
            )
            if not allowed.scalar_one():
                continue
            if (await s.execute(text(f"SELECT 1 FROM app.{table} LIMIT 1"))).first():
                visible.add(table)
        asks = (await s.execute(text("SELECT id::text FROM app.chat_search_asks"))).scalars()
        assert list(asks) == [ask]
    assert named == {"chat_search_asks", "agent_sessions", "agent_turns"}
    assert visible <= named | open_to_all, visible - named - open_to_all


async def test_one_ask_waits_at_a_time(maker: async_sessionmaker, owner: SessionContext) -> None:
    here = await _chat(maker, owner, "asking", "hi")
    await _ask(maker, owner, here, None, ended=True)
    await _ask(maker, owner, here, None)
    with pytest.raises(DBAPIError, match="chat_search_asks_waiting_idx"):
        await _ask(maker, owner, here, None)


async def test_only_a_jerv_chat_the_owner_or_his_task_started_may_ask(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    refused: list[dict[str, object]] = [
        {"agent": "curator"},
        {"origin": None},
        {"origin": "debug"},
        {"origin": "tool_review"},
        {"origin": "task", "agent": "curator"},
        {"origin": "task", "past_chats_never": True},
        {"depth": 1},
    ]
    for force in refused:
        chat = await _chat(maker, owner, "asking", "hi", force=force)
        with pytest.raises(DBAPIError, match="may not search past chats"):
            await _ask(maker, owner, chat)
    # Being barred or reading wider than general stops a chat being found, not asking.
    allowed: list[dict[str, object]] = [
        {"origin": "task"},
        {"searchable": False},
        {"domain_scopes": ["general", "location"]},
    ]
    for force in allowed:
        await _ask(maker, owner, await _chat(maker, owner, "asking", "hi", force=force))


async def test_jmolt_neither_reads_nor_answers_an_ask(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here = await _chat(maker, owner, "asking", "hi")
    await _ask(maker, owner, here, None)
    jmolt = SessionContext(
        principal_id=owner.principal_id, principal_kind="owner", auth_context="jmolt"
    )
    async with scoped_session(maker, jmolt) as s:
        assert (await s.execute(text("SELECT 1 FROM app.chat_search_asks"))).all() == []
        done = await s.execute(
            text("UPDATE app.chat_search_asks SET answer='chat', answered_at=now() RETURNING 1")
        )
        assert done.all() == []


async def test_a_turn_too_big_to_index_still_saves(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    # Distinct words, so the whole turn's vector would pass Postgres's 1 MB limit.
    huge = "pelican " + " ".join(uuid.uuid4().hex for _ in range(60_000))
    with pytest.raises(DBAPIError, match="too long for tsvector"):
        async with scoped_session(maker, owner) as s:
            await s.execute(text("SELECT to_tsvector('pg_catalog.english', :b)"), {"b": huge})
    here = await _chat(maker, owner, "asking", "hi")
    sid = await _chat(maker, owner, "big", huge, "ok")
    async with scoped_session(maker, owner) as s:
        saved = await s.execute(
            text(
                "SELECT max(length(content)) FROM app.agent_turns"
                " WHERE session_id = CAST(:sid AS uuid)"
            ),
            {"sid": sid},
        )
        assert saved.scalar_one() == len(huge)
    ask = await _ask(maker, owner, here)
    assert [h.session_id for h in (await chat_search.search(maker, ask, words="pelican")).hits] == [
        sid
    ]


async def test_any_error_in_the_index_trigger_leaves_the_turn_unindexed(
    maker: async_sessionmaker,
) -> None:
    async with scoped_session(maker, OWNER) as s:
        # A vector can't go into an integer column, so the trigger's assignment always raises.
        await s.execute(text("CREATE TEMP TABLE t (content text, search_tsv integer)"))
        await s.execute(
            text(
                "CREATE TRIGGER t BEFORE INSERT ON t"
                " FOR EACH ROW EXECUTE FUNCTION app.agent_turn_search_tsv()"
            )
        )
        await s.execute(text("INSERT INTO t (content) VALUES ('porch')"))
        assert (await s.execute(text("SELECT content, search_tsv FROM t"))).one() == ("porch", None)


def _migration(name: str = "0337_chat_search"):  # type: ignore[no-untyped-def]
    path = Path(__file__).parents[2] / f"migrations/versions/{name}.py"
    spec = importlib.util.spec_from_file_location(f"m{name}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_the_backfill_opens_the_chats_he_started_and_no_other(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    app = await _chat(maker, owner, "app", "x")
    panel = await _chat(maker, owner, "panel", "x", force={"origin": "panel"})
    once_wide = await _chat(maker, owner, "once wide", "x")
    await _chat(maker, owner, "task", "x", force={"origin": None})
    await _chat(maker, owner, "wide", "x", force={"domain_scopes": ["general", "health"]})
    await _chat(maker, owner, "brain", "x", force={"agent": "curator"})
    await _chat(maker, owner, "subject", "x", force={"subject_ids": [uuid.UUID(SUBJECT)]})
    await _chat(maker, owner, "helper", "x", force={"parent_session_id": uuid.UUID(app)})
    # The list 0337 read; the store that wrote it is gone, so the migration's own spelling.
    key = "llm_kv_conversation_excluded_sessions"

    async def backfilled(excluded: object) -> set[str]:
        async with scoped_session(maker, owner) as s:
            await s.execute(text("UPDATE app.agent_sessions SET searchable = false"))
            if excluded is not None:
                await s.execute(
                    text(
                        "INSERT INTO app.settings (key, value) VALUES (:k, CAST(:v AS jsonb))"
                        " ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"
                    ),
                    {"k": key, "v": json.dumps(excluded)},
                )
            await s.execute(text(_migration().BACKFILL_SEARCHABLE))
            rows = await s.execute(text("SELECT id FROM app.agent_sessions WHERE searchable"))
            return {str(r) for (r,) in rows}

    assert await backfilled(None) == {app, panel, once_wide}
    assert await backfilled([]) == {app, panel, once_wide}
    assert await backfilled([once_wide]) == {app, panel}
    # A list that can't be trusted reads as every chat on it, as `settings_store` has it.
    assert await backfilled({"a": 1}) == set()
    assert await backfilled([once_wide, 7]) == set()
    assert await backfilled(["x"] * 20_000) == set()


async def test_the_task_backfill_opens_the_chats_his_tasks_started(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    async def run_of(**force: object) -> str:
        chat = await _chat(
            maker, owner, "News", "x", force={"origin": None, "searchable": False, **force}
        )
        task = await TaskRepo(maker).create(
            owner,
            name="News",
            prompt="news",
            agent=str(force.get("agent", "jerv")),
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
            session_id=chat,
            run_id=None,
            trigger="schedule",
        )
        return chat

    news = await run_of()
    once_wide = await run_of()
    wide = await run_of(domain_scopes=["general", "health"])
    brain = await run_of(agent="curator")
    # Widened and put back once nothing kept the list: the floor its re-scope raised tells.
    put_back = await run_of()
    for scopes in (["general", "health"], ["general"]):
        await AgentSessionRepo(maker).set_scopes(owner, put_back, scopes)
    compacted = await run_of(replay_floor_seq=1)
    game = await _chat(maker, owner, "game", "x", force={"origin": None, "searchable": False})
    barred = await _chat(maker, owner, "barred", "x", force={"searchable": False})
    async with scoped_session(maker, owner) as s:
        await s.execute(
            text(
                "INSERT INTO app.settings (key, value) VALUES"
                " ('llm_kv_conversation_excluded_sessions', CAST(:v AS jsonb))"
                " ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"
            ),
            {"v": json.dumps([once_wide])},
        )
        migration = _migration("0347_task_chats_searchable")
        await s.execute(text(migration.BACKFILL_ORIGIN))
        await s.execute(text(migration.BACKFILL_SEARCHABLE))
        rows = await s.execute(text("SELECT id::text, origin, searchable FROM app.agent_sessions"))
        after = {r.id: (r.origin, r.searchable) for r in rows}
    assert after == {
        news: ("task", True),
        once_wide: ("task", False),
        wide: ("task", False),
        brain: ("task", False),
        put_back: ("task", False),
        compacted: ("task", False),
        game: (None, False),
        # His switch on a chat he started himself is not touched.
        barred: ("pwa", False),
    }


# ---- search and read -----------------------------------------------------------------------


async def test_search_finds_titles_questions_and_answers_but_not_tool_text(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here = await _chat(maker, owner, "asking", "porch paint")
    paint = await _chat(
        maker, owner, "Outside jobs", "Which paint for the porch?", "Satin Sage Gray suits it."
    )
    titled = await _chat(maker, owner, "Sage Gray order", "how many gallons", "two")
    ask = await _ask(maker, owner, here)

    # The words are spread over a question and its answer: the chat has them all.
    found = await chat_search.search(maker, ask, words="porch gray")
    assert [h.session_id for h in found.hits] == [paint] and found.all_words
    assert "Sage Gray" in " ".join(s.text for s in found.hits[0].snippets)
    # A title counts, and so does a word split between title and text.
    both = await chat_search.search(maker, ask, words="sage gray")
    assert {h.session_id for h in both.hits} == {paint, titled}
    split = await chat_search.search(maker, ask, words="order gallons")
    assert [h.session_id for h in split.hits] == [titled]
    # No chat has every word, so any word will do, and it says so.
    some = await chat_search.search(maker, ask, words="porch submarine")
    assert [h.session_id for h in some.hits] == [paint] and not some.all_words
    # What a tool returned and what jerv thought are not searched.
    assert (await chat_search.search(maker, ask, words="zebracorn")).hits == []
    # A hyphen joins two words, however the chat wrote them; an address is one word.
    for joined in ("sage-gray", "sage-gray.", "sage/gray"):
        hits = (await chat_search.search(maker, ask, words=joined)).hits
        assert {h.session_id for h in hits} == {paint, titled}, joined
    site = await _chat(maker, owner, "Shop", "see my-paint.example.com", "ok")
    addressed = await chat_search.search(maker, ask, words="my-paint.example.com")
    assert [h.session_id for h in addressed.hits] == [site] and addressed.all_words
    # What Postgres can't store is dropped, not an error.
    odd_text = await chat_search.search(maker, ask, words="porch\x00 \ud800gray")
    assert [h.session_id for h in odd_text.hits] == [paint]
    # Quotes, operators and backslashes are words, not syntax.
    for odd in ("porch's | !gray & (", "c:\\porch\\gray", "'"):
        try:
            await chat_search.search(maker, ask, words=odd)
        except chat_search.NothingToSearch:
            assert odd == "'"


async def test_search_by_date(maker: async_sessionmaker, owner: SessionContext) -> None:
    here = await _chat(maker, owner, "asking", "hi")
    old = await _chat(maker, owner, "Old", "porch in spring", "yes")
    new = await _chat(maker, owner, "New", "porch in winter", "no")
    async with scoped_session(maker, OWNER) as s:
        # The app role may not UPDATE turns, so the old chat's are replaced by dated ones.
        await s.execute(
            text(
                "INSERT INTO app.agent_turns (id, session_id, role, content, created_at)"
                " VALUES (gen_random_uuid(), CAST(:sid AS uuid), 'user', 'porch in march',"
                " '2025-03-05Z')"
            ),
            {"sid": old},
        )
    ask = await _ask(maker, owner, here)
    first, last = datetime(2025, 3, 1, tzinfo=UTC), datetime(2025, 4, 1, tzinfo=UTC)
    listed = await chat_search.search(maker, ask, after=first, before=last)
    assert [h.session_id for h in listed.hits] == [old]
    assert listed.hits[0].snippets[0].text == "porch in march"
    worded = await chat_search.search(maker, ask, words="porch", after=first, before=last)
    assert [h.session_id for h in worded.hits] == [old]
    titled = await chat_search.search(maker, ask, words="new", after=first, before=last)
    assert titled.hits == []
    recent = await chat_search.search(maker, ask, after=datetime(2026, 1, 1, tzinfo=UTC))
    assert {h.session_id for h in recent.hits} == {old, new}
    for words in ("", "the of and"):
        with pytest.raises(chat_search.NothingToSearch):
            await chat_search.search(maker, ask, words=words)


async def test_search_and_read_find_nothing_without_a_live_ask(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here = await _chat(maker, owner, "asking", "hi")
    past = await _chat(maker, owner, "porch", "porch paint")
    waiting = await _ask(maker, owner, here, None)
    assert (await chat_search.search(maker, waiting, words="porch")).hits == []
    assert await chat_search.read(maker, waiting, past) is None
    live = await _ask(maker, owner, here)
    assert await chat_search.read(maker, live, here) is None
    assert await chat_search.read(maker, live, "nonsense") is None


async def test_read_pages_through_a_chat(maker: async_sessionmaker, owner: SessionContext) -> None:
    here = await _chat(maker, owner, "asking", "hi")
    long = "".join(chr(97 + i % 26) for i in range(chat_search.PAGE_CHARS + 500))
    past = await _chat(maker, owner, "Porch", "one", "two", "three", long, "five", "pelican")
    ask = await _ask(maker, owner, here)

    pages = [await chat_search.read(maker, ask, past)]
    while pages[-1] is not None and pages[-1].next_start is not None:
        pages.append(await chat_search.read(maker, ask, past, start=pages[-1].next_start))
        assert len(pages) < 10
    got: dict[int, str] = {}
    for page in pages:
        assert page is not None and page.title == "Porch"
        assert sum(len(t.text) for t in page.turns) <= chat_search.PAGE_CHARS
        for t in page.turns:
            assert t.offset == len(got.get(t.seq, ""))
            got[t.seq] = got.get(t.seq, "") + t.text
    assert list(got.values()) == ["one", "two", "three", long, "five", "pelican"]
    assert pages[0] is not None and not pages[0].has_earlier
    assert pages[1] is not None and pages[1].has_earlier

    # Around a hit: the question it answers comes first, unless it would crowd the hit out.
    hit = (await chat_search.search(maker, ask, words="pelican")).hits[0].snippets[0]
    page = await chat_search.read(maker, ask, past, around=hit.seq)
    assert page is not None and [t.text for t in page.turns] == ["five", "pelican"]
    after_long = await chat_search.read(maker, ask, past, around=page.turns[0].seq)
    assert after_long is not None and [t.text for t in after_long.turns] == ["five", "pelican"]


async def test_a_page_around_a_hit_always_holds_the_hit(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here = await _chat(maker, owner, "asking", "hi")
    long = "pelican " + "x" * chat_search.PAGE_CHARS
    past = await _chat(maker, owner, "Porch", "why", long)
    ask = await _ask(maker, owner, here)
    hit = (await chat_search.search(maker, ask, words="pelican")).hits[0].snippets[0]
    page = await chat_search.read(maker, ask, past, around=hit.seq)
    assert page is not None and page.turns[0].seq == hit.seq
    first = await chat_search.read(maker, ask, past, around=page.turns[0].seq - 1)
    assert first is not None and first.turns[0].text == "why"
    for bad in (-1, 2**31 - 1, 2**70):
        assert await chat_search.read(maker, ask, past, around=bad) is None
        assert await chat_search.read(maker, ask, past, start=(0, bad)) is None


async def test_a_chat_of_short_messages_ends_where_it_ends(
    maker: async_sessionmaker, owner: SessionContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(chat_search, "_PAGE_TURNS", 4)
    here = await _chat(maker, owner, "asking", "hi")
    ask = await _ask(maker, owner, here)
    four = await chat_search.read(maker, ask, await _chat(maker, owner, "a", *"abcd"))
    assert four is not None and len(four.turns) == 4 and four.next_start is None
    past = await _chat(maker, owner, "b", *"abcdef")
    six = await chat_search.read(maker, ask, past)
    assert six is not None and len(six.turns) == 4 and six.next_start is not None
    rest = await chat_search.read(maker, ask, past, start=six.next_start)
    assert rest is not None and [t.text for t in rest.turns] == ["e", "f"]
    assert rest.next_start is None


def test_neither_query_names_a_column_that_holds_tool_text() -> None:
    source = Path(chat_search.__file__).read_text().split('"""', 2)[2]
    assert not re.search(r"\b(tools|reasoning|wire|plan|continuation)\b", source)
    assert not re.search(r"SELECT\s+(\w+\.)?\*", source)


async def test_a_tasks_own_grant_reads_for_its_window_and_no_longer(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here = await _chat(maker, owner, "morning", "hi", force={"origin": "task"})
    past = await _chat(maker, owner, "porch", "sage gray")
    asks = ChatSearchAsks(maker)
    granted = await asks.grant_task(owner, here, str(uuid.uuid4()), "Allowed by the task News")
    assert granted is not None
    assert await _seen(maker, granted) == {past}
    assert await asks.allowed_now(owner, here, granted) == "yes"
    # Claimed by the run that wrote it, so no other turn can take it as its own.
    assert await asks.claim(owner, granted, here, str(uuid.uuid4())) is None

    # Past its 30 minutes the database reads nothing, and the tool's own check agrees.
    async with scoped_session(maker, owner) as s:
        await s.execute(
            text(
                "UPDATE app.chat_search_asks SET answered_at = now() - interval '31 minutes'"
                " WHERE id = CAST(:id AS uuid)"
            ),
            {"id": granted},
        )
    assert await _seen(maker, granted) == set()
    assert await asks.allowed_now(owner, here, granted) == "ended"
    minute = timedelta(minutes=1)
    fresh = await _ask(maker, owner, here, "task", claimed=True, answered=29 * minute)
    assert await _seen(maker, fresh) == {past}
    # Only the run that wrote it holds a task's ask, so an unclaimed one reads nothing.
    assert await _seen(maker, await _ask(maker, owner, here, "task")) == set()


async def test_a_task_chat_marked_never_gets_no_grant(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here = await _chat(
        maker, owner, "morning", "hi", force={"origin": "task", "past_chats_never": True}
    )
    with pytest.raises(DBAPIError):
        await ChatSearchAsks(maker).grant_task(owner, here, str(uuid.uuid4()), "Allowed")


async def test_stop_ends_a_tasks_grant_too(
    maker: async_sessionmaker, owner: SessionContext
) -> None:
    here = await _chat(maker, owner, "morning", "hi", force={"origin": "task"})
    await _chat(maker, owner, "porch", "sage gray")
    asks = ChatSearchAsks(maker)
    granted = await asks.grant_task(owner, here, str(uuid.uuid4()), "Allowed")
    assert granted is not None
    await asks.stop(owner, here)
    assert await _seen(maker, granted) == set()
