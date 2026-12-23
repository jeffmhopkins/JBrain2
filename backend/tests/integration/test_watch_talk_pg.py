"""The Watch chat and a talk's history on a real Postgres (api/watch_talk.py, migration 0375).

The rolling chat is one owner setting naming a jerv-light chat of its own origin: made once,
found again, replaced when the owner deletes it; and a talk's history is the chat's turns since
the talk began, so a turn whose stream was cut off is still part of it."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent.session import AgentSessionRepo
from jbrain.api import watch_talk
from jbrain.db.session import SessionContext, scoped_session
from jbrain.settings_store import SqlSettingsStore
from tests.conftest import docker_available
from tests.integration.test_rls import _admin_url, _Cluster, _pg_cluster, database_url  # noqa: F401
from tests.integration.test_turn_attachments_rls import _owner_principal, maker  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


def _request(maker: async_sessionmaker) -> Any:  # noqa: F811
    state = SimpleNamespace(
        session_maker=maker,
        settings_store=SqlSettingsStore(maker),
        agent_sessions=AgentSessionRepo(maker),
    )
    return SimpleNamespace(app=SimpleNamespace(state=state))


async def _say(maker: async_sessionmaker, owner: SessionContext, sid: str, *turns: str) -> None:  # noqa: F811
    async with scoped_session(maker, owner) as s:
        for i, said in enumerate(turns):
            await s.execute(
                text(
                    "INSERT INTO app.agent_turns (id, session_id, role, content)"
                    " VALUES (gen_random_uuid(), CAST(:sid AS uuid), :role, :said)"
                ),
                {"sid": sid, "role": "user" if i % 2 == 0 else "assistant", "said": said},
            )
        await s.commit()


async def test_the_watch_chat_is_made_once_and_replaced_when_deleted(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    owner = SessionContext(principal_id=await _owner_principal(maker), principal_kind="owner")
    request = _request(maker)
    first = await watch_talk.watch_chat(request, owner)
    assert await watch_talk.watch_chat(request, owner) == first
    got = await AgentSessionRepo(maker).get(owner, first)
    assert got is not None
    assert (got.agent, got.origin, got.title) == ("jerv_light", "watch", "Watch")
    assert not got.searchable, "no later chat finds the watch's talks"
    await AgentSessionRepo(maker).delete(owner, first)
    second = await watch_talk.watch_chat(request, owner)
    assert second != first


async def test_a_talk_s_history_is_the_chat_since_it_began(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    owner = SessionContext(principal_id=await _owner_principal(maker), principal_kind="owner")
    request = _request(maker)
    sid = await watch_talk.watch_chat(request, owner)
    await _say(maker, owner, sid, "yesterday's question", "yesterday's answer")
    floor = await watch_talk._newest_seq(request, owner, sid)  # noqa: SLF001
    assert await watch_talk.talk_history(request, owner, sid, floor) == []
    await _say(maker, owner, sid, "is it raining", "No, it's dry.")
    assert await watch_talk.talk_history(request, owner, sid, floor) == [
        ("user", "is it raining"),
        ("assistant", "No, it's dry."),
    ]
