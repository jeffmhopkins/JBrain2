"""Jerv asks another chat, end to end on real Postgres (docs/plans/CROSS_CHAT_MESSAGES_PLAN.md
X1): the tool under each pass, the card and its answer, and the turn in the other chat."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain import main
from jbrain.agent.chat_message_pass import MAX_SENDS_PER_TURN, ChatMessagePass
from jbrain.agent.chat_relays import ChatRelays
from jbrain.agent.chatrelaytools import (
    ASKED,
    HELPERS_FIRST,
    NO_PASS,
    READ_ONE,
    SENT,
    SPENT,
    build_chat_message_handlers,
)
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.relay_turns import RelayRunner
from jbrain.agent.runlog import AgentRunLog
from jbrain.agent.session import AgentSessionRepo, read_context
from jbrain.agent.transcript_store import AgentTranscript
from jbrain.auth import service
from jbrain.auth.owner import owner_principal_id
from jbrain.auth.repo import SqlAuthRepo
from jbrain.config import Settings
from jbrain.db.session import SessionContext
from jbrain.llm import FakeLlmClient, LlmRouter
from jbrain.llm.types import LlmTurn, LlmUsage, ToolCall
from jbrain.main import create_app
from jbrain.models.note_conversation import AWAITING_OWNER
from jbrain.tasks.runner import LoopTurnExecutor
from tests.conftest import docker_available
from tests.integration.test_chat_relays_pg import _chat, _close, _force, owner  # noqa: F401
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


async def _call(
    maker: async_sessionmaker,
    owner: SessionContext,  # noqa: F811
    here: str | None,
    granted: ChatMessagePass | None,
    crew: Any = None,
    **arguments: object,
) -> ToolOutput:
    ctx = ToolContext(
        session=read_context(owner.principal_id, ()),
        scopes=(),
        timezone="America/New_York",
        agent_session_id=here,
        chat_message=granted,
        crew=crew,
    )
    out = await build_chat_message_handlers(maker)["message_chat"](arguments, ctx)
    assert isinstance(out, ToolOutput)
    return out


async def test_without_a_pass_nothing_is_sent(
    maker: async_sessionmaker,
    owner: SessionContext,  # noqa: F811
) -> None:
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    assert await _call(maker, owner, here, None, chat=there, message="x") == NO_PASS
    assert await _call(maker, owner, None, ChatMessagePass(), chat=there, message="x") == NO_PASS
    assert await ChatRelays(maker).due(owner) == []


async def test_a_card_ends_the_turn_and_bad_calls_record_nothing(
    maker: async_sessionmaker,
    owner: SessionContext,  # noqa: F811
) -> None:
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "Launch card")
    granted = ChatMessagePass()
    for bad in ({"chat": here, "message": "x"}, {"chat": there, "message": " "}, {"chat": there}):
        assert (await _call(maker, owner, here, granted, **bad)).failed
    waiting = ["child"]
    crew = SimpleNamespace(uncollected=lambda: waiting)
    assert await _call(maker, owner, here, granted, crew, chat=there, message="x") == HELPERS_FIRST
    waiting.clear()
    out = await _call(maker, owner, here, granted, crew, chat=there, message="make a card")
    assert out == ASKED and out.halt == AWAITING_OWNER and out.hold_round
    assert out.view is not None
    assert out.view.data["to"] == {"id": there, "title": "Launch card"}
    assert (out.view.data["words"], out.view.data["state"]) == ("make a card", "waiting")
    # The database's rule answers for a chat that can't be messaged.
    await _force(maker, owner, there, searchable=False)
    refused = await _call(maker, owner, here, ChatMessagePass(), chat=there, message="again")
    assert refused.failed and "can't message each other" in refused


async def test_under_a_grant_it_sends_with_no_card_but_never_from_the_panel(
    maker: async_sessionmaker,
    owner: SessionContext,  # noqa: F811
) -> None:
    relays = ChatRelays(maker)
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    first = await relays.draft(owner, here, there, "one")
    await relays.answer(owner, first.id, "chat")
    await _close(relays, owner, first.id)
    spoken = await _call(
        maker, owner, here, ChatMessagePass(card_only=True), chat=there, message="x"
    )
    assert spoken == ASKED
    granted = ChatMessagePass()
    sent = await _call(maker, owner, here, granted, chat=there, message="two")
    assert sent == SENT and sent.halt is None
    assert sent.view is not None and sent.view.data["sent_by"] == "grant"
    assert granted.sends == 1


async def test_a_turn_sends_at_most_two(
    maker: async_sessionmaker,
    owner: SessionContext,  # noqa: F811
) -> None:
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    granted = ChatMessagePass(sends=MAX_SENDS_PER_TURN)
    assert await _call(maker, owner, here, granted, chat=there, message="x") == SPENT


async def test_ask_allow_and_the_other_chat_answers(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    owner: SessionContext,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The whole way: the owner asks, jerv drafts the card, he allows it with an edit, and the
    other chat's turn reads it as a message from another chat, never as his words."""

    async def no_loop(_runner: object) -> None:
        await asyncio.Event().wait()

    # The test ticks the runner itself, on the model it sets.
    monkeypatch.setattr(main, "run_relay_loop", no_loop)
    key = await service.rotate_owner_key(SqlAuthRepo(maker))
    app = create_app(Settings(secure_cookies=False, database_url=database_url))

    def model(*turns: LlmTurn) -> FakeLlmClient:
        fake = FakeLlmClient(turns=list(turns), stream_chunks=[])
        app.state.llm_router = LlmRouter({"local": fake}, {"agent.turn": ("local", "test-model")})
        return fake

    def ask(there: str) -> LlmTurn:
        call = ToolCall("c", "message_chat", {"chat": there, "message": "make a launch card"})
        return LlmTurn("", (call,), "tool_use", LlmUsage(1, 1))

    with TestClient(app) as client:
        assert client.get("/api/chat-relays/x").status_code == 401
        assert client.post("/api/auth/session", json={"owner_key": key}).status_code == 204
        made = [client.post("/api/sessions", json={"agent": "jerv", "title": t}) for t in "AB"]
        here, there = (m.json()["id"] for m in made)

        def send(message: str) -> str:
            resp = client.post("/api/chat", json={"session_id": here, "message": message})
            assert resp.status_code == 200, resp.text
            return resp.text

        def last_step() -> dict[str, Any]:
            return client.get(f"/api/sessions/{here}/transcript").json()[-1]["tools"][0]

        fake = model(LlmTurn("ok", (), "end_turn", LlmUsage(1, 1)))
        send("make me a card")
        assert "message_chat" not in _offered(fake)
        fake = model(LlmTurn("ok", (), "end_turn", LlmUsage(1, 1)))
        send("Let's have a chat about the launch")
        assert "message_chat" not in _offered(fake)

        fake = model(ask(there))
        assert AWAITING_OWNER in send(
            "Can you ask that chat to build me a new card for the launch?"
        )
        assert "message_chat" in _offered(fake)
        step = last_step()
        relay = f"/api/chat-relays/{step['view']['data']['relay_id']}"
        assert client.get(relay).json()["state"] == "waiting"
        assert client.post(f"{relay}/answer", json={"answer": "maybe"}).status_code == 422
        edited = {"answer": "once", "words": "make a 16:9 launch card"}
        out = client.post(f"{relay}/answer", json=edited).json()
        assert (out["state"], out["sent_by"], out["words"]) == ("sent", "card", edited["words"])
        assert client.post(f"{relay}/answer", json={"answer": "no"}).status_code == 409

        fake = model(LlmTurn("Here is the card.", (), "end_turn", LlmUsage(1, 1)))
        runner = RelayRunner(
            relays=ChatRelays(maker),
            sessions=app.state.agent_sessions,
            executor=LoopTurnExecutor(app.state.llm_router, app.state.agent_registry),
            runlog=app.state.agent_runlog,
            transcript=app.state.agent_transcript,
            live_turns=app.state.live_turns,
            owner_principal_id=lambda: owner_principal_id(maker),
        )
        # Busy: the chat's own turn runs first.
        app.state.live_turns["r"] = SimpleNamespace(session_id=there, done=False)
        # The app's database pool lives on the client's loop, so the runner runs there too.
        portal = client.portal
        assert portal is not None
        assert portal.call(runner.tick) == 0
        del app.state.live_turns["r"]
        assert portal.call(runner.tick) == 1
        portal.call(_settled, runner)
        assert client.get(relay).json()["state"] == "done"
        [turn] = client.get(f"/api/sessions/{there}/transcript").json()
        assert turn["role"] == "assistant" and turn["content"] == "Here is the card."
        marker = turn["continuation"]["relay"]
        assert marker["from"] == {"id": here, "title": "A"}
        assert (marker["words"], marker["sent_by"]) == (edited["words"], "card")
        sent = "\n".join(getattr(m, "text", "") for m in _calls(fake)[-1]["messages"])
        assert "make a 16:9 launch card" in sent and "not the owner's own words" in sent
        got = client.get(relay).json()
        assert (got["reply"], got["reply_state"]) == ("Here is the card.", "due")
        # The reply goes back to the chat that asked, as a turn of its own.
        fake = model(LlmTurn("It made the card.", (), "end_turn", LlmUsage(1, 1)))
        runner.executor = LoopTurnExecutor(app.state.llm_router, app.state.agent_registry)
        assert portal.call(runner.tick) == 1
        portal.call(_settled, runner)
        back = client.get(f"/api/sessions/{here}/transcript").json()[-1]
        assert back["content"] == "It made the card."
        assert back["continuation"]["relay_reply"]["from"] == {"id": there, "title": "B"}
        assert back["continuation"]["relay_reply"]["reply"] == "Here is the card."
        brief = "\n".join(getattr(m, "text", "") for m in _calls(fake)[-1]["messages"])
        assert "Here is the card." in brief and "not his words" in brief
        assert "message_chat" not in _offered(fake)
        assert client.get(relay).json()["reply_state"] == "done"
        # Nothing is delivered twice, and a delivered message can't be taken back.
        assert portal.call(runner.tick) == 0
        assert client.post(f"{relay}/take-back").status_code == 409

        # A link to the chat that got it says why first.
        refused = client.post(f"/api/sessions/{there}/shares")
        assert refused.status_code == 409
        assert refused.json()["detail"]["sensitive"] == ["another chat"]
        stop = {"from_session_id": here, "to_session_id": there}
        assert client.post("/api/chat-relays/grants/stop", json=stop).status_code == 204
        assert client.get("/api/chat-relays/nope").status_code == 404
        unknown = "/api/chat-relays/00000000-0000-0000-0000-000000000000"
        assert client.get(unknown).status_code == 404
        assert client.post(f"{unknown}/answer", json={"answer": "once"}).status_code == 404
        assert client.post(f"{unknown}/take-back").status_code == 404
        # The shape the app's ChatRelay type reads.
        assert set(client.get(relay).json()) == {
            "id",
            "from_chat",
            "to",
            "words",
            "answer",
            "sent_by",
            "state",
            "reply",
            "reply_state",
            "steps",
            "asked_at",
        }
        # Both chats list it in Other chats, newest first; a junk id lists nothing.
        for chat in (here, there):
            [listed] = client.get("/api/chat-relays", params={"chat": chat}).json()
            assert (listed["id"], listed["from_chat"]["id"]) == (relay.rsplit("/", 1)[1], here)
        assert client.get("/api/chat-relays", params={"chat": "nope"}).json() == []
        client.delete("/api/auth/session")
        assert client.get("/api/chat-relays", params={"chat": here}).status_code == 401
        assert client.post(f"{relay}/take-back").status_code == 401


async def _settled(runner: RelayRunner) -> None:
    await asyncio.gather(*runner._turns)


def _calls(fake: FakeLlmClient) -> list[dict[str, Any]]:
    return [*fake.converse_calls, *fake.stream_calls]


def _offered(fake: FakeLlmClient) -> set[str]:
    return {t.name for call in _calls(fake) for t in call["tools"]}


async def test_a_turn_cut_off_by_shutdown_closes_its_message(
    maker: async_sessionmaker,
    owner: SessionContext,  # noqa: F811
) -> None:
    """A drain cancels the turn mid-run; its message must not read Working forever. And one row
    that breaks does not stop the next."""
    relays = ChatRelays(maker)
    here, there, third = [await _chat(maker, owner, n) for n in ("a", "b", "c")]
    relay = await relays.draft(owner, here, there, "make a card")
    await relays.answer(owner, relay.id, "once")
    other = await relays.draft(owner, third, here, "and another")
    await relays.answer(owner, other.id, "once")
    hang = asyncio.Event()
    entered: list[str] = []

    async def run_turn(**kw: Any) -> None:
        entered.append(kw["agent_session_id"])
        await hang.wait()

    runner = RelayRunner(
        relays=relays,
        sessions=AgentSessionRepo(maker),
        executor=SimpleNamespace(run_turn=run_turn),  # type: ignore[arg-type]
        runlog=AgentRunLog(maker),
        transcript=AgentTranscript(maker),
        live_turns={},
        owner_principal_id=lambda: owner_principal_id(maker),
    )
    real_claim = relays.claim

    async def claim(ctx: SessionContext, relay_id: str, run_id: str) -> bool:
        if relay_id == relay.id:
            raise RuntimeError("one bad row")
        return await real_claim(ctx, relay_id, run_id)

    runner.relays = SimpleNamespace(  # type: ignore[assignment]
        due=relays.due,
        claim=claim,
        finish=relays.finish,
        finish_replies=relays.finish_replies,
        replies_due=relays.replies_due,
        settle=relays.settle,
        release=relays.release,
    )
    assert await runner.tick() == 1
    runner.relays = relays
    for _ in range(100):
        if entered:
            break
        await asyncio.sleep(0.02)
    assert entered == [here]
    await runner.drain()
    cut = await relays.get(owner, other.id)
    assert cut is not None and cut.state == "failed"
    # The bad row was left for the next tick, untouched.
    still = await relays.get(owner, relay.id)
    assert still is not None and still.state == "sent"


async def test_a_busy_chat_reads_it_at_its_next_tool_step(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    owner: SessionContext,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The owner is mid-reply in the chat that was asked: the message rides in on that turn's
    next tool result, as another chat's words; the turn can't message on; its answer is the
    reply."""

    async def no_loop(_runner: object) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(main, "run_relay_loop", no_loop)
    key = await service.rotate_owner_key(SqlAuthRepo(maker))
    app = create_app(Settings(secure_cookies=False, database_url=database_url))
    with TestClient(app) as client:
        assert client.post("/api/auth/session", json={"owner_key": key}).status_code == 204
        made = [client.post("/api/sessions", json={"agent": "jerv", "title": t}) for t in "AB"]
        here, there = (m.json()["id"] for m in made)
        relays = ChatRelays(maker)
        portal = client.portal
        assert portal is not None
        relay = portal.call(relays.draft, owner, here, there, "make a launch card")
        portal.call(relays.answer, owner, relay.id, "once")

        step = ToolCall("t", "calculate", {"expression": "2+2"})
        fake = FakeLlmClient(
            turns=[
                LlmTurn("", (step,), "tool_use", LlmUsage(1, 1)),
                # Having read it, it tries to pass the message on.
                LlmTurn(
                    "",
                    (ToolCall("m", "message_chat", {"chat": here, "message": "x"}),),
                    "tool_use",
                    LlmUsage(1, 1),
                ),
                LlmTurn("4, and I made the card.", (), "end_turn", LlmUsage(1, 1)),
            ],
            stream_chunks=[],
        )
        app.state.llm_router = LlmRouter({"local": fake}, {"agent.turn": ("local", "test-model")})
        said = "what is 2+2? and ask that chat for a card"
        resp = client.post("/api/chat", json={"session_id": there, "message": said})
        assert resp.status_code == 200, resp.text
        second = "\n".join(
            str(getattr(r, "content", ""))
            for m in _calls(fake)[1]["messages"]
            for r in getattr(m, "results", ())
        )
        assert "make a launch card" in second and "not the owner's words" in second
        third = "\n".join(
            str(getattr(r, "content", ""))
            for m in _calls(fake)[2]["messages"]
            for r in getattr(m, "results", ())
        )
        assert READ_ONE in third
        got = client.get(f"/api/chat-relays/{relay.id}").json()
        assert got["state"] == "read"
        assert [s["name"] for s in got["steps"]] == ["calculate", "message_chat"]
        [*_, turn] = client.get(f"/api/sessions/{there}/transcript").json()
        [note] = turn["tools"][0]["owner_notes"]
        assert note["text"] == "make a launch card"
        assert note["relay"]["kind"] == "message" and note["relay"]["from"]["id"] == here

        runner = client.app.state.relay_runner  # type: ignore[attr-defined]
        runner.executor = LoopTurnExecutor(app.state.llm_router, app.state.agent_registry)
        portal.call(runner.tick)
        portal.call(_settled, runner)
        got = client.get(f"/api/chat-relays/{relay.id}").json()
        assert got["state"] == "done" and got["reply"] == "4, and I made the card."


async def test_the_debug_console_reads_where_each_message_stands(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    owner: SessionContext,  # noqa: F811
    tmp_path: Any,
) -> None:
    relays = ChatRelays(maker)
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    relay = await relays.draft(owner, here, there, "x" * 400)
    repo = SqlAuthRepo(maker)
    debug_key, _ = await service.mint_capability(repo, "claude", ttl_hours=1)
    app = create_app(
        Settings(
            secure_cookies=False,
            database_url=database_url,
            debug_access_enabled=True,
            blob_dir=str(tmp_path),
        )
    )
    dbg = {"Authorization": f"Bearer {debug_key}"}
    with TestClient(app) as client:
        assert client.get("/api/debug/chat-relays").status_code == 401
        got = client.get("/api/debug/chat-relays", headers=dbg, params={"state": "waiting"})
        assert got.status_code == 200, got.text
        row = next(r for r in got.json()["relays"] if r["id"] == relay.id)
        assert (row["state"], row["from"]["id"], row["to"]["id"]) == ("waiting", here, there)
        assert len(row["words"]) == 161 and row["reply"] is None
        bad = client.get("/api/debug/chat-relays", headers=dbg, params={"state": "lost"})
        assert bad.status_code == 422
        sent = client.get("/api/debug/chat-relays", headers=dbg, params={"state": "sent"})
        assert relay.id not in [r["id"] for r in sent.json()["relays"]]
