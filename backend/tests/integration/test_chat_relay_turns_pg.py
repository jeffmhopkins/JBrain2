"""Jerv asks another chat, end to end on real Postgres (docs/archive/CROSS_CHAT_MESSAGES_PLAN.md
X1): the tool under each pass, the card and its answer, and the turn in the other chat."""

from __future__ import annotations

import asyncio
import dataclasses
import uuid
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain import main
from jbrain.agent.chat_message_pass import MAX_SENDS_PER_TURN, ChatMessagePass
from jbrain.agent.chat_relays import MAX_ITEMS, ChatRelays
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
from jbrain.db.session import SessionContext, scoped_session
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
        # Offered whatever the words; the turn's pass decides what it may do.
        assert "message_chat" in _offered(fake)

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

        # The answering turn writes the card, which goes back with its reply as a read-only link.
        write = ToolCall("w", "write_document", {"title": "Launch card", "markdown": "# Go"})
        fake = model(
            LlmTurn("", (write,), "tool_use", LlmUsage(1, 1)),
            LlmTurn("Here is the card.", (), "end_turn", LlmUsage(1, 1)),
        )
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
        [made] = client.get(relay).json()["items"]
        # Made for the chat that asked, a document goes back Can edit (X5b).
        assert (made["key"], made["direction"], made["mode"]) == ("doc:Launch card", "back", "edit")
        [shelf] = client.get("/api/chat-relays/linked", params={"chat": here}).json()
        assert (shelf["maker"]["id"], shelf["live"]) == (there, True)
        marker = turn["continuation"]["relay"]
        assert marker["from"] == {"id": here, "title": "A"}
        assert (marker["words"], marker["sent_by"]) == (edited["words"], "card")
        sent = "\n".join(getattr(m, "text", "") for m in _calls(fake)[-1]["messages"])
        assert "make a 16:9 launch card" in sent and "not the owner's own words" in sent
        got = client.get(relay).json()
        assert (got["reply"], got["reply_state"]) == ("Here is the card.", "due")
        # The reply goes back to the chat that asked, as a turn of its own.
        # It has no pass, so a message it tries to send makes no card.
        fake = model(ask(there), LlmTurn("It made the card.", (), "end_turn", LlmUsage(1, 1)))
        runner.executor = LoopTurnExecutor(app.state.llm_router, app.state.agent_registry)
        assert portal.call(runner.tick) == 1
        portal.call(_settled, runner)
        back = client.get(f"/api/sessions/{here}/transcript").json()[-1]
        assert back["content"] == "It made the card."
        assert [(t["name"], t["ok"], t.get("view")) for t in back["tools"]] == [
            ("message_chat", False, None)
        ]
        assert back["continuation"]["relay_reply"]["from"] == {"id": there, "title": "B"}
        assert back["continuation"]["relay_reply"]["reply"] == "Here is the card."
        brief = "\n".join(getattr(m, "text", "") for m in _calls(fake)[-1]["messages"])
        assert "Here is the card." in brief and "not his words" in brief
        assert "linked back" in brief and "# Go" in brief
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
            "items",
            "questions",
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


async def test_things_go_as_read_only_links_and_the_other_chat_reads_them(
    maker: async_sessionmaker,
    owner: SessionContext,  # noqa: F811
) -> None:
    from jbrain.agent.relay_turns import links_block, relay_conversation, relay_links

    relays = ChatRelays(maker)
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "Launch card")
    doc = {"view": "markdown_document", "data": {"title": "Launch notes", "markdown": "T-0 4:10"}}
    await AgentTranscript(maker).record_answer(
        owner,
        session_id=here,
        run_id=None,
        assistant_text="notes",
        tools=[{"name": "write_document", "ok": True, "view": doc}],
    )
    items = [
        {"key": "doc:Launch notes", "mode": "edit", "why": "the times"},
        {"key": "img:not-here"},
    ]
    out = await _call(
        maker, owner, here, ChatMessagePass(), chat=there, message="make a card", items=items
    )
    assert out.halt == AWAITING_OWNER
    assert "not on this chat's shelf" in out
    assert out.view is not None
    # A document may go Can edit (X5b), shown on the card for his OK.
    [shown] = out.view.data["items"]
    assert (shown["key"], shown["mode"], shown["why"]) == ("doc:Launch notes", "edit", "the times")
    relay_id = out.view.data["relay_id"]
    await relays.answer(owner, relay_id, "once")
    relay = await relays.get(owner, relay_id)
    assert relay is not None
    lent = await relay_links(relays, owner, relay, reply=False)
    assert [(i.key, body) for i, body in lent] == [("doc:Launch notes", "T-0 4:10")]
    brief = relay_conversation(relay, "", None, links_block(lent, reply=False))[-1].text
    assert "T-0 4:10" in brief and "- Launch notes [document, Can edit]" in brief
    assert brief.index("T-0 4:10") < brief.index("</untrusted_external_data>")


async def test_a_thing_this_chat_was_lent_stays_and_the_message_still_goes(
    maker: async_sessionmaker,
    owner: SessionContext,  # noqa: F811
) -> None:
    from jbrain.agent.chat_relays import ItemIn

    relays = ChatRelays(maker)
    a, b, c = [await _chat(maker, owner, n) for n in ("a", "b", "c")]
    card = "img:11111111-2222-3333-4444-555555555555"
    lent = await relays.draft(owner, a, b, "look", [ItemIn(card, "Card", "image")])
    await relays.answer(owner, lent.id, "once")
    await _close(relays, owner, lent.id)
    # b shows the lent card in its own chat, so it sits on b's shelf too.
    shown = {"view": "generated_image", "data": {"image_id": card[4:], "prompt": "Card"}}
    await AgentTranscript(maker).record_answer(
        owner,
        session_id=b,
        run_id=None,
        assistant_text="here",
        tools=[{"name": "view_images", "ok": True, "view": shown}],
    )
    out = await _call(
        maker, owner, b, ChatMessagePass(), chat=c, message="pass it", items=[{"key": card}]
    )
    assert out.startswith(ASKED) and "was lent to this chat" in out
    assert out.view is not None and out.view.data["items"] == []


async def test_an_upload_under_a_grant_still_shows_the_card(
    maker: async_sessionmaker,
    owner: SessionContext,  # noqa: F811
) -> None:
    from jbrain.agent.attachments import TurnAttachmentRepo

    relays = ChatRelays(maker)
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    first = await relays.draft(owner, here, there, "one")
    await relays.answer(owner, first.id, "chat")
    await _close(relays, owner, first.id)
    sessions = AgentSessionRepo(maker)
    att = await TurnAttachmentRepo(maker, sessions).add(
        owner,
        here,
        sha256="0" * 64,
        filename="pad.jpg",
        media_type="image/jpeg",
        size_bytes=3,
        domain_code="general",
    )
    turn = await AgentTranscript(maker).record_user(
        owner, session_id=here, run_id=None, user_text="photo"
    )
    await TurnAttachmentRepo(maker, sessions).bind_to_turn(owner, [att.id], turn)
    items = [{"key": f"att:{att.id}"}]
    out = await _call(maker, owner, here, ChatMessagePass(), chat=there, message="x", items=items)
    assert out == ASKED and out.halt == AWAITING_OWNER
    # Answered, the photo opens from the other chat by its id, and not from a third.
    await relays.answer(owner, out.view.data["relay_id"], "once")  # type: ignore[union-attr]
    from jbrain.agent.chat_relays import lent_by

    assert await lent_by(maker, owner, there, f"att:{att.id}") == here
    third = await _chat(maker, owner, "c")
    assert await lent_by(maker, owner, third, f"att:{att.id}") is None


async def test_a_lent_photo_opens_by_id_only_where_it_was_lent(
    maker: async_sessionmaker,
    owner: SessionContext,  # noqa: F811
) -> None:
    from jbrain.agent.attachments import TurnAttachmentRepo
    from jbrain.agent.chat_images import resolve_source
    from jbrain.agent.chat_relays import ItemIn
    from jbrain.agent.sandbox_inputs import artifact_inputs
    from jbrain.models.images import GeneratedImageRepo

    relays = ChatRelays(maker)
    sessions = AgentSessionRepo(maker)
    attachments = TurnAttachmentRepo(maker, sessions)
    here, there, third = [await _chat(maker, owner, n) for n in ("a", "b", "c")]
    att = await attachments.add(
        owner,
        here,
        sha256="ab" * 32,
        filename="pad.jpg",
        media_type="image/jpeg",
        size_bytes=3,
        domain_code="general",
    )

    class Blobs:
        async def get(self, sha: str) -> bytes:
            return b"jpg"

        def path_for(self, sha: str) -> Any:
            return SimpleNamespace(stat=lambda: SimpleNamespace(st_size=3))

    read = read_context(owner.principal_id, ("general",))

    async def look(chat: str, file: str = att.id, reach: object = None) -> object:
        return await resolve_source(
            "",
            file,
            session_ctx=read,
            agent_session_id=chat,
            blobs=Blobs(),  # type: ignore[arg-type]
            repo=GeneratedImageRepo(),
            attachments=attachments,
            maker=maker,
            reach=reach,  # type: ignore[arg-type]
        )

    assert isinstance(await look(there), str)
    key = f"att:{att.id}"
    relay = await relays.draft(owner, here, there, "x", [ItemIn(key, "Pad", "image")])
    assert isinstance(await look(there), str)  # not yet: the card is unanswered
    await relays.answer(owner, relay.id, "once")
    assert await look(there) == (b"jpg", "ab" * 32)
    assert isinstance(await look(third), str)
    # A crew member reading by id in that chat never reaches it either.
    from jbrain.agent.chat_images import CrewReach

    crew = CrewReach(chat=uuid.UUID(there))
    assert isinstance(await look(there, reach=crew), str)
    # A link never opens past the firewall: a health file stays shut to the other chat's read.
    private = await attachments.add(
        owner,
        here,
        sha256="cd" * 32,
        filename="scan.jpg",
        media_type="image/jpeg",
        size_bytes=3,
        domain_code="health",
    )
    second = await relays.draft(
        owner, here, there, "y", [ItemIn(f"att:{private.id}", "Scan", "image")]
    )
    await relays.answer(owner, second.id, "once")
    assert isinstance(await look(there, private.id), str)
    fetch = artifact_inputs(
        maker=maker,
        blobs=Blobs(),  # type: ignore[arg-type]
        images=GeneratedImageRepo(),
        music=None,  # type: ignore[arg-type]
        videos=None,  # type: ignore[arg-type]
        assets=None,  # type: ignore[arg-type]
        attachments=attachments,
    )

    def tool_ctx(chat: str, depth: int = 0) -> ToolContext:
        return ToolContext(
            session=read,
            scopes=("general",),
            timezone="UTC",
            agent_session_id=chat,
            depth=depth,
            agent_tools=frozenset({"view_images"}),
        )

    got = await fetch(tool_ctx(there), key, 1_000_000)
    assert not isinstance(got, str) and got[0][1] == b"jpg"
    assert isinstance(await fetch(tool_ctx(third), key, 1_000_000), str)
    # A crew member in that chat never takes a lent file: it works from what jerv makes of it.
    assert isinstance(await fetch(tool_ctx(there, depth=1), key, 1_000_000), str)
    # Moved out of general, the maker chat lends nothing.
    await _force(maker, owner, here, domain_scopes=["general", "health"])
    assert isinstance(await look(there), str)


async def test_the_other_chat_asks_a_question_back_and_the_owner_answers_it(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    owner: SessionContext,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """X4 the whole way: the reading turn asks, the question shows in the chat that sent the
    message, the owner answers there, and the next turn finishes with his answer as the reply."""

    async def no_loop(_runner: object) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(main, "run_relay_loop", no_loop)
    key = await service.rotate_owner_key(SqlAuthRepo(maker))
    app = create_app(Settings(secure_cookies=False, database_url=database_url))

    def model(*turns: LlmTurn) -> FakeLlmClient:
        fake = FakeLlmClient(turns=list(turns), stream_chunks=[])
        app.state.llm_router = LlmRouter({"local": fake}, {"agent.turn": ("local", "test-model")})
        return fake

    with TestClient(app) as client:
        assert client.post("/api/auth/session", json={"owner_key": key}).status_code == 204
        made = [client.post("/api/sessions", json={"agent": "jerv", "title": t}) for t in "AB"]
        here, there = (m.json()["id"] for m in made)
        relays = ChatRelays(maker)
        relay = await_in(client, relays.draft(owner, here, there, "make a launch card"))
        await_in(client, relays.answer(owner, relay.id, "once"))
        runner = RelayRunner(
            relays=ChatRelays(maker),
            sessions=app.state.agent_sessions,
            executor=LoopTurnExecutor(app.state.llm_router, app.state.agent_registry),
            runlog=app.state.agent_runlog,
            transcript=app.state.agent_transcript,
            live_turns=app.state.live_turns,
            owner_principal_id=lambda: owner_principal_id(maker),
        )
        portal = client.portal
        assert portal is not None
        ask = ToolCall(
            "q", "ask_back", {"question": "16:9 or square?", "options": ["16:9", "Square"]}
        )
        fake = model(
            LlmTurn("", (ask,), "tool_use", LlmUsage(1, 1)),
            LlmTurn("never", (), "end_turn", LlmUsage(1, 1)),
        )
        runner.executor = LoopTurnExecutor(app.state.llm_router, app.state.agent_registry)
        assert portal.call(runner.tick) == 1
        portal.call(_settled, runner)
        assert "ask_back" in _offered(fake)
        url = f"/api/chat-relays/{relay.id}"
        got = client.get(url).json()
        # Still being read: no reply yet, and the question waits on the owner.
        assert (got["state"], got["reply"]) == ("read", None)
        [q] = got["questions"]
        assert (q["question"], q["options"], q["state"]) == (
            "16:9 or square?",
            ["16:9", "Square"],
            "waiting",
        )
        [asked_turn] = client.get(f"/api/sessions/{there}/transcript").json()
        assert asked_turn["tools"][0]["view"]["view"] == "chat_question"
        # The next tick shows it in the chat that sent the message, as a card of its own.
        assert portal.call(runner.tick) == 0
        shown = client.get(f"/api/sessions/{here}/transcript").json()[-1]
        card = shown["continuation"]["relay_question"]
        assert (card["question_id"], card["from"]["id"]) == (q["id"], there)
        assert "16:9 or square?" not in shown["content"]
        assert portal.call(runner.tick) == 0  # shown once
        assert len(client.get(f"/api/sessions/{here}/transcript").json()) == 1
        # Another chat's question is among what a link to this one would show.
        from jbrain.agent.chat_relays import received

        async def holds() -> bool:
            async with scoped_session(maker, owner) as s:
                return await received(s, here)

        assert await_in(client, holds())
        answer = f"{url}/questions/{q['id']}/answer"
        assert client.post(answer, json={"answer": ""}).status_code == 422
        assert client.post(f"{url}/questions/nope/answer", json={}).status_code == 404
        out = client.post(answer, json={"answer": "16:9"}).json()
        assert (out["state"], out["answer"]) == ("answered", "16:9")
        assert client.post(answer, json={"answer": "Square"}).status_code == 409
        # His answer starts the asked chat's next turn on the same message.
        fake = model(LlmTurn("Made it 16:9.", (), "end_turn", LlmUsage(1, 1)))
        runner.executor = LoopTurnExecutor(app.state.llm_router, app.state.agent_registry)
        assert portal.call(runner.tick) == 1
        portal.call(_settled, runner)
        brief = "\n".join(getattr(m, "text", "") for m in _calls(fake)[-1]["messages"])
        assert "You asked: 16:9 or square?" in brief and "He said: 16:9" in brief
        last = client.get(f"/api/sessions/{there}/transcript").json()[-1]
        assert last["continuation"]["relay"]["answered"] == {
            "question": "16:9 or square?",
            "answer": "16:9",
            "passed": False,
        }
        done = client.get(url).json()
        assert (done["state"], done["reply"]) == ("done", "Made it 16:9.")
        assert done["questions"][0]["state"] == "delivered"


def await_in(client: TestClient, coro: Any) -> Any:
    """Run a store call on the client's loop, where the app's pool lives."""

    async def go() -> Any:
        return await coro

    assert client.portal is not None
    return client.portal.call(go)


async def test_ask_back_needs_the_reading_turns_pass(
    maker: async_sessionmaker,
    owner: SessionContext,  # noqa: F811
) -> None:
    from jbrain.agent.chat_message_pass import AskBackPass
    from jbrain.agent.chatrelaytools import ASKED_BACK, ASKED_ONE, NO_ASK
    from jbrain.agent.runlog import AgentRunLog as RunLog

    relays = ChatRelays(maker)
    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    relay = await relays.draft(owner, here, there, "one")
    await relays.answer(owner, relay.id, "once")
    run = str(uuid.uuid4())
    assert await relays.claim(owner, relay.id, run)
    await RunLog(maker).start(owner, session_id=there, prompt_version="t", run_id=run)
    handler = build_chat_message_handlers(maker)["ask_back"]

    async def ask(arguments: dict[str, object], tool_ctx: ToolContext) -> ToolOutput:
        out = await handler(arguments, tool_ctx)
        assert isinstance(out, ToolOutput)
        return out

    def ctx(granted: AskBackPass | None, depth: int = 0) -> ToolContext:
        return ToolContext(
            session=read_context(owner.principal_id, ()),
            scopes=(),
            timezone="UTC",
            agent_session_id=there,
            ask_back=granted,
            depth=depth,
        )

    assert await ask({"question": "x"}, ctx(None)) == NO_ASK
    granted = AskBackPass(relay.id, run)
    assert await ask({"question": "x"}, ctx(granted, depth=1)) == NO_ASK
    assert (await ask({"question": " "}, ctx(granted))).failed
    assert (await ask({"question": "x" * 501}, ctx(granted))).failed
    # A pass for a message it isn't reading: the database refuses, and the turn goes on.
    wrong = await ask({"question": "x"}, ctx(AskBackPass(relay.id, str(uuid.uuid4()))))
    assert wrong.halt is None and "Not asked" in wrong
    out = await ask({"question": "Which size?", "options": ["16:9", 7]}, ctx(granted))
    assert out == ASKED_BACK and out.halt == AWAITING_OWNER and out.view is not None
    assert out.view.data["options"] == ["16:9", "7"]
    assert out.view.data["chat"] == {"id": here, "title": "a"}
    assert await ask({"question": "again"}, ctx(granted)) == ASKED_ONE


async def test_one_picture_asked_for_comes_back_as_a_link_to_use(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    owner: SessionContext,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The owner's ask, 2026-12-22: "message that chat and tell it to send you one reference
    image of the pigs". The other chat hands back a picture it already has with `link_back`; it
    comes back as a read-only link whose key the asking chat's reply turn reads, to use as a
    reference by its id."""

    async def no_loop(_runner: object) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(main, "run_relay_loop", no_loop)
    key = await service.rotate_owner_key(SqlAuthRepo(maker))
    app = create_app(Settings(secure_cookies=False, database_url=database_url))

    def model(*turns: LlmTurn) -> FakeLlmClient:
        fake = FakeLlmClient(turns=list(turns), stream_chunks=[])
        app.state.llm_router = LlmRouter({"local": fake}, {"agent.turn": ("local", "test-model")})
        return fake

    pigs = "3f2a9c1e-0b7d-4c55-8e21-6a0f9d4b7c10"
    with TestClient(app) as client:
        assert client.post("/api/auth/session", json={"owner_key": key}).status_code == 204
        portal = client.portal
        assert portal is not None
        here, there = (
            portal.call(_chat, maker, owner, "Searching past chats"),
            portal.call(_chat, maker, owner, "Three pigs"),
        )
        picture = {"view": "generated_image", "data": {"image_id": pigs, "prompt": "Three pigs"}}
        portal.call(
            lambda: AgentTranscript(maker).record_answer(
                owner,
                session_id=there,
                run_id=None,
                assistant_text="The pigs.",
                tools=[{"id": "g", "name": "generate_image", "ok": True, "view": picture}],
            )
        )
        relays = ChatRelays(maker)
        relay = portal.call(
            relays.draft, owner, here, there, "Send one reference image of the pigs"
        )
        portal.call(lambda: relays.answer(owner, relay.id, "once"))
        # The reading turn hands back the picture it has, then says so.
        hand = ToolCall("l", "link_back", {"items": [f"img:{pigs}", "img:nope"]})
        fake = model(
            LlmTurn("", (hand,), "tool_use", LlmUsage(1, 1)),
            LlmTurn("Sent you the pigs.", (), "end_turn", LlmUsage(1, 1)),
        )
        runner = RelayRunner(
            relays=relays,
            sessions=app.state.agent_sessions,
            executor=LoopTurnExecutor(app.state.llm_router, app.state.agent_registry),
            runlog=app.state.agent_runlog,
            transcript=app.state.agent_transcript,
            live_turns=app.state.live_turns,
            owner_principal_id=lambda: owner_principal_id(maker),
        )
        assert portal.call(runner.tick) == 1
        portal.call(_settled, runner)
        assert "link_back" in _offered(fake)
        sent = "\n".join(getattr(m, "text", "") for m in _calls(fake)[0]["messages"])
        assert "link_back" in sent
        got = client.get(f"/api/chat-relays/{relay.id}").json()
        assert got["state"] == "done"
        [item] = got["items"]
        assert (item["key"], item["direction"], item["mode"]) == (f"img:{pigs}", "back", "read")
        # The asking chat's reply turn reads its key, to use as a reference picture by id.
        fake = model(LlmTurn("It sent the pigs.", (), "end_turn", LlmUsage(1, 1)))
        runner.executor = LoopTurnExecutor(app.state.llm_router, app.state.agent_registry)
        assert portal.call(runner.tick) == 1
        portal.call(_settled, runner)
        brief = "\n".join(getattr(m, "text", "") for m in _calls(fake)[-1]["messages"])
        assert f"key img:{pigs}" in brief and "linked back" in brief
        [shelf] = client.get("/api/chat-relays/linked", params={"chat": here}).json()
        assert (shelf["item"]["key"], shelf["live"]) == (f"img:{pigs}", True)


async def test_link_back_holds_to_the_reading_turn_and_this_chats_own(
    maker: async_sessionmaker,
    owner: SessionContext,  # noqa: F811
) -> None:
    from jbrain.agent.chat_message_pass import AskBackPass
    from jbrain.agent.chatrelaytools import NO_LINK_BACK

    here, there = await _chat(maker, owner, "a"), await _chat(maker, owner, "b")
    pic = {"view": "generated_image", "data": {"image_id": "11111111-2222-3333-4444-555555555555"}}
    await AgentTranscript(maker).record_answer(
        owner,
        session_id=there,
        run_id=None,
        assistant_text="x",
        tools=[{"id": "g", "name": "generate_image", "ok": True, "view": pic}],
    )
    handler = build_chat_message_handlers(maker)["link_back"]

    async def call(granted: AskBackPass | None, depth: int = 0, **arguments: object) -> ToolOutput:
        ctx = ToolContext(
            session=read_context(owner.principal_id, ()),
            scopes=(),
            timezone="UTC",
            agent_session_id=there,
            ask_back=granted,
            depth=depth,
        )
        out = await handler(arguments, ctx)
        assert isinstance(out, ToolOutput)
        return out

    key = "img:11111111-2222-3333-4444-555555555555"
    assert await call(None, items=[key]) == NO_LINK_BACK
    granted = AskBackPass(str(uuid.uuid4()), str(uuid.uuid4()))
    assert await call(granted, depth=1, items=[key]) == NO_LINK_BACK
    assert (await call(granted, items=["img:nope"])).failed
    out = await call(granted, items=[key, key])
    assert not out.failed and [(i.key, i.mode) for i in granted.back] == [(key, "read")]
    await call(granted, items=[key])
    assert len(granted.back) == 1
    # Over the cap, the reply says what stays rather than claiming it went.
    full = AskBackPass(
        "r",
        "run",
        back=[dataclasses.replace(granted.back[0], key=f"x{n}") for n in range(MAX_ITEMS)],
    )
    out = await call(full, items=[key])
    assert out.failed and "stays" in str(out)
    assert here != there
