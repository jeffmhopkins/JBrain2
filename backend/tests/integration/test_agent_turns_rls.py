"""Migration 0020 against real Postgres: a session's transcript persists in order
(user then assistant, with the assistant turn's tool sources) and the table is
owner-only (CLAUDE.md rule 3)."""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.agent.runlog import AgentRunLog
from jbrain.agent.session import AgentSessionRepo
from jbrain.agent.transcript_store import AgentTranscript
from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.db.session import SessionContext, scoped_session
from tests.conftest import docker_available
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _owner(maker: async_sessionmaker) -> SessionContext:
    await service.rotate_owner_key(SqlAuthRepo(maker))
    async with scoped_session(maker, SessionContext(principal_kind="owner")) as session:
        pid = (
            await session.execute(text("SELECT id FROM app.principals WHERE kind = 'owner'"))
        ).scalar()
    return SessionContext(principal_id=str(pid), principal_kind="owner")


async def test_transcript_persists_in_order_and_is_owner_only(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    sessions = AgentSessionRepo(maker)
    info = await sessions.create(owner, domain_scopes=["general"], title="ask")
    run_id = await AgentRunLog(maker).start(owner, session_id=info.id, prompt_version="v1")

    store = AgentTranscript(maker)
    await store.record_exchange(
        owner,
        session_id=info.id,
        run_id=run_id,
        user_text="when was I born?",
        assistant_text="March 19, 1986.",
        tools=[
            {
                "id": "c1",
                "name": "search",
                "ok": True,
                "sources": [{"note_id": "n1", "domain": "general", "snippet": "born"}],
            }
        ],
    )

    turns = await store.load(owner, info.id)
    assert [(t.role, t.content) for t in turns] == [
        ("user", "when was I born?"),
        ("assistant", "March 19, 1986."),
    ]
    # The assistant turn carries the Worked-block sources.
    assert turns[1].tools[0]["name"] == "search"
    assert turns[1].tools[0]["sources"][0]["note_id"] == "n1"

    # Owner-only: a non-owner principal sees no turns and loads nothing.
    token = SessionContext(principal_kind="capability_token", domain_scopes=("general",))
    async with scoped_session(maker, token) as session:
        assert (await session.execute(text("SELECT count(*) FROM app.agent_turns"))).scalar() == 0
    assert await store.load(token, info.id) == []


async def test_record_answer_persists_the_answer_only(maker: async_sessionmaker) -> None:
    # A deferred-analysis auto-resume is driven by a server-authored system notice, not owner
    # input — so it records the ASSISTANT answer only. No user turn is written, so reopening
    # the chat never replays a pseudo-owner "guest blurb"; the answer stands after the card.
    owner = await _owner(maker)
    sessions = AgentSessionRepo(maker)
    info = await sessions.create(owner, domain_scopes=["general"], title="analysis")
    run_id = await AgentRunLog(maker).start(owner, session_id=info.id, prompt_version="v1")

    store = AgentTranscript(maker)
    await store.record_answer(
        owner,
        session_id=info.id,
        run_id=run_id,
        assistant_text="Here's the breakdown outline:\n- Point one",
        tools=[{"id": "c1", "name": "read_external_video", "ok": True, "sources": []}],
    )

    turns = await store.load(owner, info.id)
    assert [(t.role, t.content) for t in turns] == [
        ("assistant", "Here's the breakdown outline:\n- Point one"),
    ]
    assert turns[0].tools[0]["name"] == "read_external_video"
    assert turns[0].plan is None


async def test_a_coder_turns_plan_round_trips(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    info = await AgentSessionRepo(maker).create(owner, domain_scopes=["general"], title="c")
    store = AgentTranscript(maker)
    plan = [{"content": "fix it", "status": "completed", "priority": "high"}]
    await store.record_answer(
        owner, session_id=info.id, run_id=None, assistant_text="done", tools=[], plan=plan
    )
    turns = await store.load(owner, info.id)
    assert turns[0].plan == plan


async def test_child_tool_steps_and_reasoning_round_trip(maker: async_sessionmaker) -> None:
    # A spawned child now records its tool steps + reasoning (previously dropped as tools=[])
    # to its own session via the same record_exchange path — so reopening the sub-agent
    # replays its Worked list + thinking and the trace is debuggable. The richer step dicts
    # (web_sources, offsets) must serialize into the tools JSONB and load back intact.
    owner = await _owner(maker)
    sessions = AgentSessionRepo(maker)
    info = await sessions.create(owner, domain_scopes=["general"], title="child")
    run_id = await AgentRunLog(maker).start(owner, session_id=info.id, prompt_version="v1")

    store = AgentTranscript(maker)
    await store.record_exchange(
        owner,
        session_id=info.id,
        run_id=run_id,
        user_text="extract the questions from the video",
        assistant_text="Q1 …; Q2 …",
        tools=[
            {
                "id": "c1",
                "name": "read_external_video",
                "ok": True,
                "args": {"url": "https://youtu.be/x"},
                "sources": [],
                "web_sources": [{"url": "https://youtu.be/x", "title": "Interview"}],
                "text_offset": 0,
                "reasoning_offset": 12,
                "summary": "transcript excerpt …",
            }
        ],
        reasoning="let me read the whole transcript in order",
    )

    turns = await store.load(owner, info.id)
    assistant = turns[1]
    assert assistant.reasoning == "let me read the whole transcript in order"
    step = assistant.tools[0]
    assert step["name"] == "read_external_video"
    assert step["web_sources"][0]["url"] == "https://youtu.be/x"
    assert step["reasoning_offset"] == 12


async def test_the_wire_record_round_trips_and_stays_owner_only(maker: async_sessionmaker) -> None:
    # Migration 0223: the turn as the model was sent it, for the exact replay
    # (docs/reference/PROMPT_CACHE.md). The arguments are a STRING inside the JSONB, so the
    # object's key reordering cannot touch them; the column rides the table's owner-only RLS.
    owner = await _owner(maker)
    info = await AgentSessionRepo(maker).create(owner, domain_scopes=["general"], title="w")
    run_id = await AgentRunLog(maker).start(owner, session_id=info.id, prompt_version="v1")
    wire = {
        "v": 1,
        "rounds": [
            {
                "text": "",
                "reasoning": "look first",
                "model": "flash",
                "calls": [{"id": "c1", "name": "search", "arguments": '{"q": "x", "a": 1}'}],
            }
        ],
        "input": {"head": [], "tail": ["[now]", "what?"]},
    }
    store = AgentTranscript(maker)
    await store.record_exchange(
        owner,
        session_id=info.id,
        run_id=run_id,
        user_text="what?",
        assistant_text="x.",
        tools=[{"id": "c1", "name": "search", "ok": True, "summary": "r"}],
        wire=wire,
    )
    await store.record_answer(
        owner, session_id=info.id, run_id=run_id, assistant_text="y.", tools=[], wire=None
    )
    # A plain reopen does not read the record at all (deferred, raise-on-load).
    assert all(t.wire is None for t in await store.load(owner, info.id))
    user, answered, answer_only = await store.load(owner, info.id, with_wire=True)
    assert user.wire is None and answer_only.wire is None
    assert answered.wire is not None and answered.wire == wire
    assert answered.wire["rounds"][0]["calls"][0]["arguments"] == '{"q": "x", "a": 1}'
    token = SessionContext(principal_kind="capability_token", domain_scopes=("general",))
    async with scoped_session(maker, token) as session:
        seen = await session.execute(
            text("SELECT count(*) FROM app.agent_turns WHERE wire IS NOT NULL")
        )
        assert seen.scalar() == 0
