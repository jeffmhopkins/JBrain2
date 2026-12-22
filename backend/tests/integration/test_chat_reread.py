"""Which chats the keeper reads again after an engine restart, and what each was last sent
(`agent/chat_reread.py`), from stored rows under the owner's RLS."""

import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any, cast

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.agent.chat_reread import RECENT, ChatRereads
from jbrain.agent.continuation import InChatSteps
from jbrain.agent.runlog import AgentRunLog
from jbrain.agent.toolregistry import ToolRegistry
from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.db.session import SessionContext, scoped_session
from jbrain.llm import AssistantMessage, LlmMessage, UserMessage, local_catalog
from tests.conftest import docker_available
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

GUFO = local_catalog.GUFO_QWEN4_ID
STAMP = {"provider": "local", "model": GUFO, "reasoning_effort": "high", "user_message": "hi"}


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _owner(maker: async_sessionmaker) -> SessionContext:
    await service.rotate_owner_key(SqlAuthRepo(maker))
    async with scoped_session(maker, SessionContext(principal_kind="owner")) as s:
        pid = (await s.execute(text("SELECT id FROM app.principals WHERE kind = 'owner'"))).scalar()
    return SessionContext(principal_id=str(pid), principal_kind="owner")


async def _chat(
    maker: async_sessionmaker,
    owner: SessionContext,
    title: str,
    *,
    ago: timedelta = timedelta(),
    agent: str = "jerv",
    origin: str | None = "pwa",
    stamp: dict[str, Any] | None = STAMP,
) -> str:
    sid = str(uuid.uuid4())
    async with scoped_session(maker, owner) as s:
        await s.execute(
            text(
                "INSERT INTO app.agent_sessions"
                " (id, principal_id, agent, domain_scopes, origin, title, context_tokens)"
                " VALUES (:id, :pid, :agent, '{}', :origin, :title, 1234)"
            ),
            {
                "id": sid,
                "pid": owner.principal_id,
                "agent": agent,
                "origin": origin,
                "title": title,
            },
        )
    if stamp is not None:
        run = await AgentRunLog(maker).start(
            owner, session_id=sid, prompt_version="v", call_stamp=stamp
        )
        async with scoped_session(maker, owner) as s:
            await s.execute(
                text(
                    "UPDATE app.runs SET started_at = now() - CAST(:ago AS interval) WHERE id = :id"
                ),
                {"id": run, "ago": ago},
            )
    return sid


class _Steps(InChatSteps):
    """Its replay is the unit suite's; here it answers with the owner's `words`."""

    words = "hello"

    async def history(
        self, owner_ctx: SessionContext, sid: str
    ) -> tuple[list[LlmMessage], list[str]] | None:
        return [UserMessage(text=self.words), AssistantMessage(text="hi")], [self.words]


class _Registry:
    def schemas_for(self, _scopes: object, _allow: object, _extra: object, hidden: Any) -> list:
        return [n for n in ("jcontrol", "jstream", "search_chats") if n not in hidden]


def _rereads(maker: async_sessionmaker, owner: SessionContext, words: str = "hello") -> ChatRereads:
    none = cast(Any, None)
    steps = _Steps(maker=maker, router=none, sessions=none, transcript=none, blobs=none)
    steps.words = words

    async def owner_id() -> str | None:
        return owner.principal_id

    return ChatRereads(
        maker=maker, registry=cast(ToolRegistry, _Registry()), steps=steps, owner_id=owner_id
    )


async def test_only_the_owners_own_recent_chats_count_the_latest_reply_first(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    async with scoped_session(maker, owner) as s:
        await s.execute(text("DELETE FROM app.agent_sessions"))
    old = await _chat(maker, owner, "old", ago=RECENT + timedelta(hours=1))
    # However long ago, the chat replied in last is always one of them.
    assert [c.id for c in await _rereads(maker, owner).recent()] == [old]
    await _chat(maker, owner, "a task", origin=None, stamp=None)
    await _chat(maker, owner, "a debug chat", origin="debug")
    await _chat(maker, owner, "another persona", agent="teacher")
    await _chat(maker, owner, "an outcome", stamp={**STAMP, "on_request": None})
    earlier = await _chat(maker, owner, "earlier", ago=timedelta(hours=2))
    # A scheduled task's chat the owner went on with.
    latest = await _chat(maker, owner, "latest", ago=timedelta(hours=1), origin=None)
    recent = await _rereads(maker, owner).recent()
    assert [(c.id, c.title, c.tokens) for c in recent] == [
        (latest, "latest", 1234),
        (earlier, "earlier", 1234),
    ]


async def test_a_chat_is_read_as_its_last_owner_turn_was_sent(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    sid = await _chat(maker, owner, "chat", stamp=None)
    rereads = _rereads(maker, owner)
    runlog = AgentRunLog(maker)

    async def ran(stamp: dict[str, Any]) -> None:
        await runlog.start(owner, session_id=sid, prompt_version="v", call_stamp=stamp)

    assert await rereads.prompt(sid, GUFO) is None  # nothing says what it ran on
    await ran(STAMP)  # a turn from before the stamp named its on-request tools
    prompt = await rereads.prompt(sid, GUFO)
    assert prompt is not None
    assert prompt.messages == [UserMessage(text="hello")]
    assert (prompt.tools, prompt.effort) == ([], "high")
    assert await _rereads(maker, owner, "use jcontrol please").prompt(sid, GUFO) is None

    await ran({**STAMP, "on_request": ["jcontrol"], "reasoning_effort": "low"})
    # A turn the owner did not write says nothing of what his next one is offered.
    await ran({**STAMP, "on_request": None})
    prompt = await _rereads(maker, owner, "use jcontrol please").prompt(sid, GUFO)
    assert prompt is not None
    assert (prompt.tools, prompt.effort) == (["jcontrol"], "low")

    await ran({**STAMP, "model": "another", "on_request": []})
    assert await rereads.prompt(sid, GUFO) is None
