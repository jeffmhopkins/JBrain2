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

from jbrain.agent.session import AgentSessionRepo
from jbrain.agent.transcript_store import AgentTranscript
from jbrain.db.session import SessionContext, scoped_session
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


async def test_rewind_takes_the_latest_exchange_and_its_continuations(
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
    )
    # A plan step that ran on by itself after the answer belongs to the same exchange.
    await transcript.record_answer(
        owner, session_id=chat, run_id=None, assistant_text="step 2", tools=[]
    )

    rewound = await transcript.rewind_last_exchange(owner, chat, expect_text=" add the litter box ")

    assert rewound is not None
    assert rewound.old_text == "add the litter box"
    assert rewound.calls == [{"name": "save_note", "args": {"title": "Cat go-bag"}}]
    turns = await transcript.load(owner, chat)
    assert [(t.role, t.content) for t in turns] == [("user", "q1"), ("assistant", "a1")]


async def test_rewind_refuses_a_message_that_is_no_longer_the_latest(
    maker: async_sessionmaker,
) -> None:
    transcript, owner, chat = await _chat(maker)
    await transcript.record_exchange(
        owner, session_id=chat, run_id=None, user_text="q2", assistant_text="a2", tools=[]
    )

    assert await transcript.rewind_last_exchange(owner, chat, expect_text="q1") is None
    assert len(await transcript.load(owner, chat)) == 4


async def test_rewind_frees_the_files_for_the_edited_message(maker: async_sessionmaker) -> None:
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

    assert await transcript.rewind_last_exchange(owner, chat, expect_text="look") is not None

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
    # RLS isolation for the DELETE grant the `turn_meta` migration adds: a capability token holding every scope
    # sees no turn to rewind, and the chat is untouched.
    transcript, owner, chat = await _chat(maker)
    token = SessionContext(
        principal_kind="capability_token", domain_scopes=("general", "health", "finance")
    )

    assert await transcript.rewind_last_exchange(token, chat, expect_text="q1") is None
    async with scoped_session(maker, token) as session:
        await session.execute(
            text("DELETE FROM app.agent_turns WHERE session_id = :sid"), {"sid": uuid.UUID(chat)}
        )
    assert len(await transcript.load(owner, chat)) == 2
