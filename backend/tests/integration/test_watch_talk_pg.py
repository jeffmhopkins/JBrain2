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
    assert (got.agent, got.origin) == ("jerv_light", "watch")
    assert got.title.startswith("Watch - ") and str(got.created_at.year) in got.title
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


async def test_a_new_day_starts_a_new_watch_chat(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    owner = SessionContext(principal_id=await _owner_principal(maker), principal_kind="owner")
    request = _request(maker)
    yesterday = await watch_talk.watch_chat(request, owner)
    async with scoped_session(maker, owner) as s:
        await s.execute(
            text(
                "UPDATE app.agent_sessions SET created_at = now() - interval '2 days'"
                " WHERE id = CAST(:sid AS uuid)"
            ),
            {"sid": yesterday},
        )
        await s.commit()
    today = await watch_talk.watch_chat(request, owner)
    assert today != yesterday
    assert await watch_talk.watch_chat(request, owner) == today


async def test_today_s_chat_from_before_the_day_names_takes_the_day_s_name(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    owner = SessionContext(principal_id=await _owner_principal(maker), principal_kind="owner")
    request = _request(maker)
    repo = AgentSessionRepo(maker)
    sid = await watch_talk.watch_chat(request, owner)
    await repo.rename(owner, sid, watch_talk.WATCH_CHAT_TITLE)
    assert await watch_talk.watch_chat(request, owner) == sid
    got = await repo.get(owner, sid)
    assert got is not None and got.title.startswith("Watch - ")
    await repo.rename(owner, sid, "Walk to school")
    await watch_talk.watch_chat(request, owner)
    got = await repo.get(owner, sid)
    assert got is not None and got.title == "Walk to school", "a name the owner gave is kept"


async def test_a_talk_s_first_turn_keeps_where_it_began(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    """The user turn's marker is written with the turn: the app's role may append turns, never
    change them."""
    from jbrain.agent.transcript_store import AgentTranscript

    owner = SessionContext(principal_id=await _owner_principal(maker), principal_kind="owner")
    sid = await watch_talk.watch_chat(_request(maker), owner)
    marker = {"talk_began": "2026-12-24T15:00:00+00:00"}
    await AgentTranscript(maker).record_exchange(
        owner,
        session_id=sid,
        run_id=None,
        user_text="what time is it",
        assistant_text="It's 10 AM.",
        tools=[],
        user_marker=marker,
    )
    async with scoped_session(maker, owner) as s:
        rows = (
            await s.execute(
                text(
                    "SELECT role, continuation FROM app.agent_turns"
                    " WHERE session_id = CAST(:sid AS uuid) ORDER BY seq"
                ),
                {"sid": sid},
            )
        ).all()
    assert [(r.role, r.continuation) for r in rows] == [("user", marker), ("assistant", None)]
