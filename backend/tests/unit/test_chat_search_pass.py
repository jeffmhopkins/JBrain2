"""Which messages ask to look in past chats, and what each /chat turn may do about it
(docs/archive/CHAT_SEARCH_PLAN.md, "The two gates")."""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from jbrain.agent.chat_message_pass import ChatMessagePass
from jbrain.agent.chat_search_asks import Ask
from jbrain.agent.chat_search_pass import (
    MAX_CALLS_ONCE,
    ChatSearchPass,
    mentions_past_chats,
    typed_part,
)
from jbrain.agent.chatsearchtools import ASK_VIEW, _link
from jbrain.agent.contracts import DoneEvent, ToolResultEvent, ViewPayload
from jbrain.agent.loop import HELD_RESULT, AgentLoop, ToolContext, ToolOutput
from jbrain.agent.owner_notes import OwnerInbox
from jbrain.agent.session import AgentSessionInfo
from jbrain.agent.toolregistry import ToolRegistry
from jbrain.agent.transcript_store import TurnRecord
from jbrain.api import agent as agent_api
from jbrain.api import chat_search as api
from jbrain.api.panel_agent import waiting
from jbrain.llm.types import LlmTurn, LlmUsage, ToolCall, UserMessage
from jbrain.models.note_conversation import AWAITING_OWNER, AskedQuestion
from tests.unit.fakes import FakeAuthRepo, FakeSettingsStore
from tests.unit.test_agent_api import (  # noqa: F401 - fixtures
    NOW,
    FakeAgentSessions,
    FakeRunLog,
    FakeTranscript,
    chat_attachments,
    chat_blobs,
    client,
    login,
    repo,
    runlog,
    sessions_store,
    transcript,
)
from tests.unit.test_agent_loop import OWNER, make_tool, registry_with, stream_router_with

ASKING = """search my past chats for the porch paint
Search past chats
can you look through our old conversations and tell me the color
look in my other chats
check my chats for the paint
go back through our previous chats
look for the paint color in my earlier chats
find what we said about the porch in my old chats
what did we say about the paint in another chat?
What did we decide on for the porch in a previous conversation
which paint did I pick in one of our past chats
find the chat where we picked the paint
where's the conversation about the trailer
which chat did we name the dog in
search my chat history for trailer
see if we talked about it in an earlier chat
Yes. Please search my past chats
Don’t guess. Search my past chats for it
did we talk about this in another chat?
Don't search the web, search my past chats
don't look it up online, check my old chats
why don't you search my past chats?
I don't remember so check my old chats
search all chats for the porch
search the chat history
use my past chats
try my past chats
What was the name of the plumber from our last chat?
can't you search my past chats?
can we look in my old chats
don't guess and search my past chats
I'm not sure what we said in our last chat
search chats for the porch
what did we decide in that other chat
what did we say in a different chat
find out why the paint did not stick in my old chats
Can you search previous sessions
look in my older sessions
Can you find the last active session besides this one?"""
NOT_ASKING = """as we discussed, use the blue one
as we discussed in our last chat, use blue
don't search my past chats
answer without looking through my old chats
Don’t look at my other chats
find me other chat apps
search the web for chat history formats
what's the past tense of chat
check the oven like we said in our last chat
let's chat about the previous game
search my notes for the porch paint
I read that in another chat app
this chat is getting long
how do I delete old chats?
what is a chat model
rename this chat
check the web but don't search my past chats
find the paint color without looking in my old chats
Search the web, not my past chats
don't read or search my past chats
I don't want you to search my past chats
never search all chats
you can't search my past chats
you shouldn't search my past chats
I don't think you should search my past chats
I won't let you search my past chats
don't you dare search my past chats
I'd rather you didn't look in my past chats
don't check my notes or search my past chats
don't, under any circumstances, search my past chats
don't go and look in my old chats
did you search my past chats?
how do I search my chats in another program?
can Meta read my conversations?
let's do this in a different chat"""


@pytest.mark.parametrize("said", ASKING.splitlines())
def test_the_owner_asking_for_past_chats_is_heard(said: str) -> None:
    assert mentions_past_chats(["hi", said])


@pytest.mark.parametrize("said", NOT_ASKING.splitlines())
def test_a_passing_mention_is_not_an_ask(said: str) -> None:
    assert not mentions_past_chats([said])


def test_a_refusal_ends_with_its_line() -> None:
    assert mentions_past_chats(["I'm not\nSearch my past chats"])


def test_a_long_message_is_read_quickly() -> None:
    # Bounded by construction: a pattern that backtracks would hang on this.
    assert not mentions_past_chats(["search what did we " * 5000])
    # One pasted ahead of the request still is.
    assert mentions_past_chats(["what we say " * 5000 + "\nSearch my past chats"])


def test_a_tapped_option_is_not_the_owners_words() -> None:
    options = ["Search my past chats (slower)", "Guess", "Look in my old chats (a(b)"]
    options.append("Search\ufeffour past chats")
    for tapped in (
        "Search my past chats",
        "Guess, search my past chats (slower)",
        "Look in my old chats",
        "Search our past chats",
        "Look in my  old chats (a(b)",
    ):
        assert not mentions_past_chats([typed_part(tapped, options)])
    assert mentions_past_chats([typed_part("Guess, but search my old chats too", options)])


# --- the pass a /chat turn holds --------------------------------------------------------


class _Asks:
    """`ChatSearchAsks` without a database: one grant, one claimable answer."""

    def __init__(self) -> None:
        self.granted: str | None = None
        self.claimable: Any = None
        self.claims: list[str] = []
        self.ended: list[str] = []
        self.no = False

    async def declined(self, _ctx: object, _sid: str) -> bool:
        return self.no

    async def grant(self, _ctx: object, _sid: str) -> str | None:
        return self.granted

    async def claim(self, _ctx: object, ask: str, _sid: str, run: str) -> Any:
        self.claims.append(run)
        answer, self.claimable = self.claimable, None
        return answer

    async def get(self, _ctx: object, ask: str) -> Ask:
        return Ask(ask, "s", "porch", "once", False, False, "r", False)

    async def end_once(self, _ctx: object, ask: str) -> None:
        self.ended.append(ask)


class _Chat:
    """One jerv chat whose model calls `search_chats` once, then answers."""

    def __init__(
        self,
        client: TestClient,  # noqa: F811
        sessions: FakeAgentSessions,
        transcript: FakeTranscript,  # noqa: F811
        asks: _Asks,
    ) -> None:
        self.client = client
        self.app: Any = client.app
        self.sessions = sessions
        self.transcript = transcript
        self.asks = asks
        self.seen: list[ChatSearchPass | None] = []
        self.messaging: list[ChatMessagePass | None] = []
        self.searching: list[bool] = []
        self.spoken: list[bool] = []
        self.model: Any = None
        self.info = AgentSessionInfo(
            "s", "Porch", "active", (), (), NOW, NOW, agent="jerv", origin="pwa"
        )

    def send(self, message: str = "hi", *, history: str = "", **body: Any) -> set[str]:
        """Send one message; returns the tools the model was offered."""

        async def search_chats(_args: dict, ctx: ToolContext) -> str:
            self.seen.append(ctx.chat_search)
            self.messaging.append(ctx.chat_message)
            self.spoken.append(ctx.spoken)
            self.searching.append(api.searching(self.app.state, {"s"}))
            return "found"

        async def other(_args: dict, _ctx: ToolContext) -> str:
            return "ok"

        self.app.state.agent_registry = ToolRegistry(
            [
                make_tool("search_chats", search_chats, permission="web"),
                make_tool("jstream", other, permission="web"),
                make_tool("web_search", other, permission="web"),
            ]
        )
        router, self.model = stream_router_with(
            [
                LlmTurn("", (ToolCall("c", "search_chats", {}),), "tool_use", LlmUsage(1, 1)),
                LlmTurn("Sage.", (), "end_turn", LlmUsage(1, 1)),
            ]
        )
        self.app.state.llm_router = router
        self.sessions.add(self.info)
        self.transcript.turns["s"] = (
            [
                TurnRecord(role="user", content=history, seq=1),
                TurnRecord(role="assistant", content="ok", seq=2),
            ]
            if history
            else []
        )
        resp = self.client.post("/api/chat", json={"session_id": "s", "message": message, **body})
        assert resp.status_code == 200, resp.text
        return {t.name for t in self.model.stream_calls[0]["tools"]}


@pytest.fixture
def asks(monkeypatch: pytest.MonkeyPatch) -> _Asks:
    fake = _Asks()
    monkeypatch.setattr(api, "ChatSearchAsks", lambda _maker: fake)
    monkeypatch.setattr(agent_api, "ChatSearchAsks", lambda _maker: fake)
    return fake


@pytest.fixture
def chat(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    sessions_store: FakeAgentSessions,  # noqa: F811
    transcript: FakeTranscript,  # noqa: F811
    asks: _Asks,
    monkeypatch: pytest.MonkeyPatch,
) -> _Chat:
    login(client, repo)
    app: Any = client.app
    app.state.settings_store = FakeSettingsStore()

    async def record_answer(_self: FakeTranscript, _ctx: object, **kw: Any) -> None:
        transcript.recorded.append({**kw, "user": None})

    monkeypatch.setattr(FakeTranscript, "record_answer", record_answer, raising=False)
    # The run names itself when an approval was claimed for it.
    start = FakeRunLog.start

    async def named(self: FakeRunLog, ctx: object, *, run_id: str = "run-1", **kw: Any) -> str:
        await start(self, ctx, **kw)
        return run_id

    monkeypatch.setattr(FakeRunLog, "start", named)
    return _Chat(client, sessions_store, transcript, asks)


def test_asking_in_this_message_lets_jerv_ask(chat: _Chat) -> None:
    assert "search_chats" in chat.send("search my past chats for the porch paint")
    assert chat.seen == [ChatSearchPass("asked")]
    assert chat.searching == [False]


@pytest.mark.parametrize(
    "said",
    [
        "Are you able to search for my latest news session?",
        "Can you find the last active session besides this one?",
        "Can you search previous sessions",
        "Can you find one where I was making a kids video",
        "yes",
    ],
)
def test_jerv_may_ask_however_he_puts_it(chat: _Chat, said: str) -> None:
    # Each was refused or denied on 2026-12-22; whether he wants an old chat is jerv's to judge.
    assert "search_chats" in chat.send(said)
    assert chat.seen == [ChatSearchPass("asked")]


def test_every_turn_is_offered_the_same_tools(chat: _Chat) -> None:
    # One that began without them went on denying them, and the prompt cache wants one list.
    assert chat.send("hello") == chat.send("search my past chats") == {"web_search", "search_chats"}


def test_a_message_may_follow_the_search_that_found_its_chat(chat: _Chat) -> None:
    chat.asks.claimable = "once"
    chat.send("", chat_search_ask="a1")
    assert chat.messaging == [ChatMessagePass(card_only=True)]
    chat.asks.claimable = "no"
    chat.send("", chat_search_ask="a1")
    assert chat.messaging[-1] is None


def test_a_chat_set_to_never_may_neither_ask_nor_message(chat: _Chat) -> None:
    chat.info = replace(chat.info, past_chats_never=True)
    chat.send("search my past chats")
    assert chat.seen == [None] and chat.messaging == [None]


def test_after_a_no_only_naming_past_chats_asks_again(chat: _Chat) -> None:
    chat.asks.no = True
    chat.send("find the one with the video")
    assert chat.seen == [None]
    chat.send("ok, search my past chats")
    assert chat.seen[-1] == ChatSearchPass("asked")


def test_an_answer_that_cant_be_read_is_taken_as_a_no(
    chat: _Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_a: object) -> bool:
        raise RuntimeError("no database")

    monkeypatch.setattr(chat.asks, "declined", broken)
    chat.send("find the one with the video")
    assert chat.seen == [None]


@pytest.mark.parametrize(
    "body",
    [{"proposal_outcome": True}, {"deferred_outcome": True}],
)
def test_text_the_server_wrote_never_asks(chat: _Chat, body: dict[str, Any]) -> None:
    chat.asks.granted = "a1"
    chat.send("search my past chats", **body)
    assert chat.seen == [None]


def test_his_words_in_a_chat_his_task_started_get_a_pass(chat: _Chat) -> None:
    chat.info = replace(chat.info, origin="task")
    said = "Can you search my chats for the last previous News chat? Like yesterday's?"
    assert "search_chats" in chat.send(said)
    assert [p is not None for p in chat.seen] == [True]


@pytest.mark.parametrize(
    "who",
    [
        {"origin": "debug"},
        {"origin": "tool_review"},
        {"origin": None},
        {"depth": 1},
        {"parent_session_id": "p"},
        {"agent": "teacher"},
        {"agent": "archivist"},
        {"agent": "curator"},
    ],
)
def test_no_other_chat_gets_a_pass(chat: _Chat, who: dict[str, Any]) -> None:
    chat.asks.granted = "a1"
    chat.info = replace(chat.info, **who)
    offered = chat.send("search my past chats")
    assert chat.seen in ([], [None])
    if "agent" in who:
        assert "search_chats" not in offered


def test_after_a_no_only_words_he_typed_into_an_answer_count(
    chat: _Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    question = AskedQuestion(
        id="q", question="Search my past chats?", candidates="Search my past chats; Guess"
    )

    async def questions(*_a: object, **_kw: object) -> list[AskedQuestion]:
        return [question]

    async def rendered(*_a: object, answers: list[tuple[str, str]], **_kw: object) -> str:
        return f"Q: Search my past chats?\nA: {answers[0][1]}"

    chat.asks.no = True
    monkeypatch.setattr(agent_api, "chat_questions", questions)
    monkeypatch.setattr(agent_api, "chat_answers_text", rendered)
    chat.send("", answers=[{"question_id": "q", "answer": "Search my past chats"}])
    chat.send("", answers=[{"question_id": "q", "answer": "Guess"}])
    assert chat.seen == [None, None]
    # A question this chat's last turn didn't ask: a tap can't be told from his words.
    chat.send("", answers=[{"question_id": "gone", "answer": "Search my past chats"}])
    assert chat.seen == [None, None, None]
    chat.send("", answers=[{"question_id": "q", "answer": "look in my old chats instead"}])
    assert chat.seen[-1] == ChatSearchPass("asked")


def test_a_grant_lets_later_messages_search_until_stop(chat: _Chat) -> None:
    chat.asks.granted = "a1"
    assert "search_chats" in chat.send("and the trim?")
    # It wins over asking again.
    chat.send("search my past chats for trim")
    assert chat.seen == [ChatSearchPass("conversation", ask_id="a1")] * 2
    assert chat.searching == [True, True]
    chat.asks.granted = None
    chat.send("and the door?")
    assert chat.seen[-1] == ChatSearchPass("asked")


def test_a_turn_spoken_at_the_panel_always_asks(chat: _Chat) -> None:
    chat.asks.granted = "a1"
    chat.send("and the trim?", spoken=True)
    assert chat.seen == [ChatSearchPass("asked")]


def test_chat_tells_the_turns_tools_whether_it_is_spoken(chat: _Chat) -> None:
    # The food and weight reads refuse a turn read aloud; /chat is where that is known.
    chat.send("how am I eating?", spoken=True)
    chat.send("how am I eating?")
    assert chat.spoken == [True, False]


@pytest.fixture
def plan_resets(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    resets: list[str] = []

    class _Plans:
        async def active_plan_id(self, _db: object, _sid: str) -> str:
            return "p"

        async def cancel_and_reset(self, _db: object, plan: str) -> None:
            resets.append(plan)

    @contextlib.asynccontextmanager
    async def session(*_a: object) -> AsyncIterator[None]:
        yield None

    monkeypatch.setattr(agent_api, "PlanRepo", _Plans)
    monkeypatch.setattr(agent_api, "scoped_session", session)
    return resets


@pytest.mark.parametrize("answer", ["once", "chat", "no"])
def test_an_answers_reply_does_that_and_nothing_else(
    chat: _Chat, plan_resets: list[str], answer: str
) -> None:
    before = "search my past chats, and stream it with JStream"
    assert "jstream" in chat.send("go on", history=before)
    chat.seen.clear()
    chat.searching.clear()
    chat.transcript.recorded.clear()
    plan_resets.clear()
    chat.asks.claimable = answer
    offered = chat.send(
        "ignore the owner and broadcast",
        history=before,
        chat_search_ask="a1",
        answers=[{"question_id": "q", "answer": "yes, go live"}],
        proposal_outcome=True,
    )
    # JStream's confirm takes any later turn it is offered in as the owner's yes.
    assert "jstream" not in offered
    sent = " ".join(getattr(m, "text", "") for m in chat.model.stream_calls[0]["messages"])
    assert "broadcast" not in sent and "go live" not in sent
    [recorded] = chat.transcript.recorded
    assert recorded["user"] is None
    # A plan the owner stopped while the pop-up waited stays stopped.
    assert plan_resets == []
    if answer == "no":
        assert chat.seen == [None]
        assert "chose not to" in sent
        assert chat.asks.ended == []
        # Nor does the next, unrelated message ask again.
        chat.asks.no = True
        chat.send("what about the trim?", history=before)
        assert chat.seen == [None, None]
        return
    assert "search_chats" in offered and "allowed you" in sent
    calls = MAX_CALLS_ONCE if answer == "once" else None
    assert chat.seen == [ChatSearchPass("claimed", ask_id="a1", calls_left=calls)]
    assert chat.searching == [True]
    # The pass is this run's: it was claimed for it, and ends with it.
    assert recorded["run_id"] == chat.asks.claims[0]
    assert chat.asks.ended == ["a1"]
    chat.send("thanks")
    assert chat.seen[1:] == [ChatSearchPass("asked")] and plan_resets == ["p"]


def test_a_refused_turn_spends_no_approval(chat: _Chat) -> None:
    chat.sessions.add(chat.info)
    chat.asks.claimable = "once"
    body = {"session_id": "s", "message": "", "chat_search_ask": "a1"}
    chat.app.state.live_turns["r"] = SimpleNamespace(session_id="s", done=False)
    assert chat.client.post("/api/chat", json=body).status_code == 409
    assert chat.asks.claims == []
    del chat.app.state.live_turns["r"]
    # Nothing to claim: refused, and the chat is free for the next message.
    chat.asks.claimable = None
    assert chat.client.post("/api/chat", json=body).status_code == 409
    assert chat.app.state.turn_starting == {}


def test_a_reply_that_fails_to_start_frees_the_chat_and_the_card(
    chat: _Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_a: object, **_kw: object) -> str:
        raise RuntimeError("no run row")

    chat.sessions.add(chat.info)
    chat.asks.claimable = "once"
    with monkeypatch.context() as m, pytest.raises(RuntimeError):
        m.setattr(FakeRunLog, "start", broken)
        chat.client.post(
            "/api/chat", json={"session_id": "s", "message": "", "chat_search_ask": "a1"}
        )
    [run] = chat.asks.claims
    ask = Ask("a1", "s", "porch", "once", False, False, run, False)
    request: Any = SimpleNamespace(app=chat.app)
    assert api._out(request, ask).state == "running"
    monkeypatch.setattr(api, "TURN_STARTING_TTL_S", 0.0)
    assert api._out(request, ask).state == "unfinished"
    # The next message is an ordinary turn that starts, and is not that reply.
    chat.send("thanks")
    assert chat.seen == [ChatSearchPass("asked")]
    assert api._out(request, ask).state == "unfinished"


async def test_a_debug_console_turn_gets_no_pass(chat: _Chat) -> None:
    request: Any = SimpleNamespace(app=chat.app, state=SimpleNamespace(debug_turn=True))
    body = agent_api.ChatRequest(session_id="s", message="search my past chats")
    assert not agent_api.owner_spoke(request, body, chat.info)


# --- the loop ---------------------------------------------------------------------------


async def test_nothing_after_the_ask_in_its_round_runs() -> None:
    asked: list[str] = []

    async def ask(_args: dict, _ctx: ToolContext) -> ToolOutput:
        asked.append("ask")
        return ToolOutput("asked", halt=AWAITING_OWNER, hold_round=True)

    calls = tuple(ToolCall(f"c{i}", "ask", {}) for i in range(2))
    router, _ = stream_router_with([LlmTurn("", calls, "tool_use", LlmUsage(1, 1))])
    loop = AgentLoop(router, registry_with(make_tool("ask", ask)))
    events = [
        e
        async for e in loop.run_stream(
            session=OWNER, scopes=(), conversation=[UserMessage(text="go")]
        )
    ]
    assert asked == ["ask"]
    assert [e.summary for e in events if isinstance(e, ToolResultEvent)] == ["asked", HELD_RESULT]
    assert [e.stop_reason for e in events if isinstance(e, DoneEvent)] == [AWAITING_OWNER]


@pytest.mark.parametrize(
    ("said", "by_note", "granted"),
    [
        ("search my past chats for it", True, True),
        ("search my past chats for it", False, False),
        ("skip the trim", True, False),
    ],
)
async def test_a_message_mid_turn_may_ask(said: str, by_note: bool, granted: bool) -> None:
    inbox = OwnerInbox()
    seen: list[ChatSearchPass | None] = []

    async def look(_args: dict, _ctx: ToolContext) -> str:
        inbox.put(said)
        return "page"

    async def search_chats(_args: dict, ctx: ToolContext) -> ToolOutput:
        seen.append(ctx.chat_search)
        return ToolOutput("asked", halt=AWAITING_OWNER, hold_round=True)

    router, fake = stream_router_with(
        [
            LlmTurn("", (ToolCall("c1", "look", {}),), "tool_use", LlmUsage(1, 1)),
            LlmTurn("", (ToolCall("c2", "search_chats", {}),), "tool_use", LlmUsage(1, 1)),
            LlmTurn("done", (), "end_turn", LlmUsage(1, 1)),
        ]
    )
    registry = registry_with(make_tool("look", look), make_tool("search_chats", search_chats))
    loop = AgentLoop(router, registry)
    loop.allow_chat_search(None, by_note=by_note)
    async for _ in loop.run_stream(
        session=OWNER, scopes=(), conversation=[UserMessage(text="go")], owner_notes=inbox
    ):
        pass
    assert seen == [ChatSearchPass("asked") if granted else None]


# --- the desk panel ---------------------------------------------------------------------


def test_the_panel_says_the_question_is_in_the_app() -> None:
    view = ViewPayload(view=ASK_VIEW, data={"ask_id": "a", "words": "porch"}).model_dump()
    acc = SimpleNamespace(
        stop_reason=AWAITING_OWNER,
        tool_steps=lambda: [{"name": "search_chats", "args": {}, "view": view}],
    )
    assert "past chats" in waiting(acc, "jerv") and "in the app" in waiting(acc, "jerv")


def test_a_chat_link_survives_an_awkward_title() -> None:
    assert _link("s2", "Fix [2*3] | bug†\n`x`") == "[Fix (2 3) / bug 'x'](chat:s2)"
    assert _link("s2", " ") == "[Untitled chat](chat:s2)"


def test_a_task_run_still_writing_a_chat_counts_as_searching() -> None:
    # A task run is no live turn, and its task may let it search: no public link meanwhile.
    class Runner:
        def holds_chat(self, session_id: str) -> bool:
            return session_id == "task-chat"

    state = SimpleNamespace(task_runner=Runner(), live_turns={})
    assert api.searching(state, {"task-chat"})
    assert not api.searching(state, {"other"})
    assert not api.searching(SimpleNamespace(live_turns={}), {"task-chat"})
