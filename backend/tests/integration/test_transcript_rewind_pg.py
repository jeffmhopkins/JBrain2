"""The message menu's edit-and-rerun on real Postgres (agent/message_refs.py): the owner's latest
message and everything after it come off the chat, its files go back to waiting, and nothing moves
unless the message is the one the PWA edited. An owner turn's references round-trip in `meta`."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.agent.chat_shares import mint_share
from jbrain.agent.session import AgentSessionRepo
from jbrain.agent.transcript_store import AgentTranscript
from jbrain.db.session import SessionContext, chat_share_context, scoped_session
from tests.conftest import docker_available
from tests.integration.test_rls import OWNER, database_url  # noqa: F401
from tests.integration.test_transcript_elapsed_pg import _owner

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _chat(maker: async_sessionmaker) -> tuple[AgentTranscript, SessionContext, str]:
    owner = await _owner(maker)
    chat = await AgentSessionRepo(maker).create(
        owner, domain_scopes=["general"], title="t", agent="jerv"
    )
    transcript = AgentTranscript(maker)
    await transcript.record_exchange(
        owner, session_id=chat.id, run_id=None, user_text="q1", assistant_text="a1", tools=[]
    )
    return transcript, owner, chat.id


async def test_an_edit_replaces_the_latest_exchange_only_when_its_answer_lands(
    maker: async_sessionmaker,
) -> None:
    transcript, owner, chat = await _chat(maker)
    saved = {"id": "c1", "name": "save_note", "ok": True, "args": {"title": "Cat go-bag"}}
    await transcript.record_exchange(
        owner,
        session_id=chat,
        run_id=None,
        user_text="add the litter box",
        assistant_text="added",
        tools=[saved],
        user_meta={"refs": [{"kind": "quote", "role": "assistant", "seq": 2, "excerpt": "a1"}]},
    )
    # A plan step that ran on by itself after the answer belongs to the same exchange.
    await transcript.record_answer(
        owner, session_id=chat, run_id=None, assistant_text="step 2", tools=[]
    )

    peek = await transcript.peek_last_exchange(owner, chat, expect_text=" add the litter box ")

    assert peek is not None
    assert peek.old_text == "add the litter box"
    assert peek.calls == [{"name": "save_note", "args": {"title": "Cat go-bag"}}]
    assert peek.meta is not None and peek.meta["refs"][0]["excerpt"] == "a1"
    # A peek touches nothing: a rerun that never finishes leaves the old exchange standing.
    assert len(await transcript.load(owner, chat)) == 5

    await transcript.record_exchange(
        owner,
        session_id=chat,
        run_id=None,
        user_text="add the full litter box",
        assistant_text="added it",
        tools=[],
        replaces=peek.seq,
    )

    turns = await transcript.load(owner, chat)
    assert [(t.role, t.content) for t in turns] == [
        ("user", "q1"),
        ("assistant", "a1"),
        ("user", "add the full litter box"),
        ("assistant", "added it"),
    ]


async def test_a_peek_refuses_a_message_that_is_no_longer_the_latest(
    maker: async_sessionmaker,
) -> None:
    transcript, owner, chat = await _chat(maker)
    await transcript.record_exchange(
        owner, session_id=chat, run_id=None, user_text="q2", assistant_text="a2", tools=[]
    )

    assert await transcript.peek_last_exchange(owner, chat, expect_text="q1") is None


async def test_a_rerun_appends_when_the_chat_moved_on_meanwhile(
    maker: async_sessionmaker,
) -> None:
    transcript, owner, chat = await _chat(maker)
    peek = await transcript.peek_last_exchange(owner, chat, expect_text="q1")
    assert peek is not None
    # Another device's turn lands while the rerun runs: its exchange is not the rerun's to take.
    await transcript.record_exchange(
        owner, session_id=chat, run_id=None, user_text="q2", assistant_text="a2", tools=[]
    )

    await transcript.record_exchange(
        owner,
        session_id=chat,
        run_id=None,
        user_text="q1 fixed",
        assistant_text="a1 again",
        tools=[],
        replaces=peek.seq,
    )

    contents = [t.content for t in await transcript.load(owner, chat)]
    assert contents == ["q1", "a1", "q2", "a2", "q1 fixed", "a1 again"]


async def test_a_rerun_frees_the_files_for_the_edited_message(maker: async_sessionmaker) -> None:
    transcript, owner, chat = await _chat(maker)
    turn_id = await transcript.record_exchange(
        owner, session_id=chat, run_id=None, user_text="look", assistant_text="seen", tools=[]
    )
    att = uuid.uuid4()
    async with scoped_session(maker, OWNER) as session:
        await session.execute(
            text(
                "INSERT INTO app.turn_attachments"
                " (id, session_id, turn_id, domain_code, filename, media_type, size_bytes,"
                "  sha256)"
                " VALUES (:id, :sid, :tid, 'general', 'a.png', 'image/png', 3, 'k')"
            ),
            {"id": att, "sid": uuid.UUID(chat), "tid": uuid.UUID(turn_id)},
        )
    peek = await transcript.peek_last_exchange(owner, chat, expect_text="look")
    assert peek is not None

    await transcript.record_exchange(
        owner,
        session_id=chat,
        run_id=None,
        user_text="look again",
        assistant_text="seen again",
        tools=[],
        replaces=peek.seq,
    )

    async with scoped_session(maker, OWNER) as session:
        left = (
            await session.execute(
                text("SELECT turn_id FROM app.turn_attachments WHERE id = :id"), {"id": att}
            )
        ).scalar_one()
    assert left is None


async def test_an_owner_turn_keeps_its_references(maker: async_sessionmaker) -> None:
    transcript, owner, chat = await _chat(maker)
    meta = {"refs": [{"kind": "quote", "role": "assistant", "seq": 2, "excerpt": "a1"}]}
    await transcript.record_exchange(
        owner,
        session_id=chat,
        run_id=None,
        user_text="which one?",
        assistant_text="that one",
        tools=[],
        user_meta=meta,
    )

    turns = await transcript.load(owner, chat)

    assert turns[2].meta == meta
    assert turns[3].meta is None
    assert turns[2].at is not None


async def test_only_the_owner_can_take_a_turn_back(maker: async_sessionmaker) -> None:
    # RLS isolation for the DELETE grant the `turn_meta` migration adds. A capability token
    # holding every scope sees no turn to peek at, and neither it nor a share visitor (who can
    # READ this chat's turns) can delete one.
    transcript, owner, chat = await _chat(maker)
    token = SessionContext(
        principal_kind="capability_token", domain_scopes=("general", "health", "finance")
    )
    minted = await mint_share(maker, owner, chat)
    assert minted is not None
    _, link = minted
    visitor = chat_share_context(link.id)
    async with scoped_session(maker, visitor) as session:
        seen = await session.execute(text("SELECT count(*) FROM app.agent_turns"))
        assert seen.scalar_one() == 2

    assert await transcript.peek_last_exchange(token, chat, expect_text="q1") is None
    for ctx in (token, visitor):
        async with scoped_session(maker, ctx) as session:
            await session.execute(
                text("DELETE FROM app.agent_turns WHERE session_id = :sid"),
                {"sid": uuid.UUID(chat)},
            )
    assert len(await transcript.load(owner, chat)) == 2
