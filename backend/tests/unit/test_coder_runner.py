"""The Coder runner (CODER_SESSIONS_PLAN §3 step 7, §5 C3), against a scripted OpenCode behind a
fake relay: one turn from connect to close, the ACP session kept, resumed, loaded or replaced,
the owner's Stop, the caps and budgets, holds, and a turn surviving an api restart (detached
at shutdown, reattached at boot from its recorded relay sequence)."""

from __future__ import annotations

import asyncio
import contextlib
import functools
import json
import struct
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from jbrain.coder import acp_client
from jbrain.coder import acp_translate as tr
from jbrain.coder import runner as rn
from jbrain.coder import sessions as cs
from jbrain.coder.acp_translate import Translator
from jbrain.coder.runner import CoderRunner, CoderTurn, TurnRefused
from jbrain.coder.sessions import CoderRefused
from jbrain.settings_store import CoderSettings
from tests.unit.test_coder_sessions import OWNER, FakeRepo, Keys, _row, make_deps

SID = "abcdefghijk"
CHAT = "11111111-1111-1111-1111-111111111111"
GW = "10.230.0.40"
CLOSE = object()


def update(session_update: str, **fields: Any) -> dict[str, Any]:
    return {"sessionUpdate": session_update, **fields}


def chunk(text: str) -> dict[str, Any]:
    return update("agent_message_chunk", content={"type": "text", "text": text})


class Agent:
    """OpenCode in the sandbox, as the relay sees it: every line it writes is numbered and
    kept, so a reconnect replays from any sequence."""

    def __init__(
        self,
        *,
        resume: bool = False,
        load: bool = False,
        generation: int = 1,
        on_prompt: Any = None,
    ) -> None:
        self.resume = resume
        self.load = load
        self.generation = generation
        self.lines: list[tuple[int, bytes]] = []
        self.seq = 0
        self.socket: RelaySocket | None = None
        self.received: list[dict[str, Any]] = []
        self.connects: list[tuple[str, str]] = []
        self.on_prompt = on_prompt or self.answer
        self.prompt: dict[str, Any] | None = None
        self.session_id = "ses_new"
        self.load_replay: list[dict[str, Any]] = [chunk("old history")]
        self.load_hangs = False
        self.load_fails = False
        self.new_result: dict[str, Any] | None = None
        self.boot = "boot-1"
        self.resume_hangs = False
        self.mode: str | None = None
        self.mode_error: dict[str, Any] | None = None
        self.mode_exits = False

    # --- writing ---

    def emit(self, msg: dict[str, Any], kind: int = acp_client.KIND_AGENT) -> None:
        self.seq += 1
        line = json.dumps(msg).encode()
        self.lines.append((self.seq, line))
        if self.socket is not None:
            self.socket.inbox.put_nowait(struct.pack("!QB", self.seq, kind) + line)

    def reply(self, msg_id: Any, result: Any = None, error: Any = None) -> None:
        body: dict[str, Any] = {"jsonrpc": "2.0", "id": msg_id}
        body["error" if error is not None else "result"] = error if error is not None else result
        self.emit(body)

    def notify(self, upd: dict[str, Any], session: str | None = None) -> None:
        self.emit(
            {
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {"sessionId": session or self.session_id, "update": upd},
            }
        )

    # --- OpenCode's behaviour ---

    def handle(self, msg: dict[str, Any]) -> None:
        self.received.append(msg)
        method = msg.get("method")
        if method == "initialize":
            caps: dict[str, Any] = {"loadSession": self.load}
            if self.resume:
                caps["sessionCapabilities"] = {"resume": {}}
            self.reply(msg["id"], {"protocolVersion": 1, "agentCapabilities": caps})
        elif method == "session/new":
            self.session_id = "ses_new"
            self.reply(msg["id"], self.new_result or {"sessionId": self.session_id})
        elif method == "session/resume":
            if self.resume_hangs:
                return
            self.session_id = msg["params"]["sessionId"]
            self.reply(msg["id"], {})
        elif method == "session/load":
            self.session_id = msg["params"]["sessionId"]
            for upd in self.load_replay:
                self.notify(upd)
            if self.load_fails:
                self.reply(msg["id"], error={"code": 1, "message": "no such session"})
            elif not self.load_hangs:
                self.reply(msg["id"], {})
        elif method == "session/set_mode":
            if self.mode_exits:
                self.emit({"relay": "exit", "code": 1}, acp_client.KIND_RELAY)
            elif self.mode_error is not None:
                self.reply(msg["id"], error=self.mode_error)
            else:
                self.mode = msg["params"]["modeId"]
                self.reply(msg["id"], {})
        elif method == "session/prompt":
            self.prompt = msg
            self.on_prompt(self, msg)
        elif method == "session/cancel" and self.prompt is not None:
            self.reply(self.prompt["id"], {"stopReason": "cancelled"})

    @staticmethod
    def answer(agent: Agent, msg: dict[str, Any]) -> None:
        agent.notify(chunk("Done."))
        agent.notify(update("tool_call", toolCallId="c1", title="Read a.py", kind="read"))
        agent.notify(update("tool_call_update", toolCallId="c1", status="completed"))
        agent.reply(msg["id"], {"stopReason": "end_turn"})

    @staticmethod
    def hang(agent: Agent, _msg: dict[str, Any]) -> None:
        agent.notify(chunk("Working"))
        agent.notify(update("tool_call", toolCallId="c1", title="npm test", kind="execute"))

    def methods(self) -> list[str]:
        return [str(m.get("method")) for m in self.received]

    async def connect(self, url: str, secret: str) -> RelaySocket:
        self.connects.append((url, secret))
        return RelaySocket(self)


class RelaySocket:
    def __init__(self, agent: Agent) -> None:
        self.agent = agent
        self.inbox: asyncio.Queue[Any] = asyncio.Queue()
        self.started = False

    async def send(self, message: str | bytes) -> None:
        data = json.loads(message)
        if not self.started:
            self.started = True
            after = data["after"]
            hello = {
                "relay": "hello",
                "first": 1,
                "next": self.agent.seq + 1,
                "agent": self.agent.generation,
                "boot": self.agent.boot,
            }
            self.inbox.put_nowait(json.dumps(hello))
            if after >= 0:
                for seq, line in self.agent.lines:
                    if seq > after:
                        self.inbox.put_nowait(struct.pack("!QB", seq, 0) + line)
            self.agent.socket = self
            return
        self.agent.handle(data)

    async def recv(self) -> str | bytes:
        item = await self.inbox.get()
        if item is CLOSE:
            raise ConnectionError("relay closed")
        return item

    async def close(self) -> None:
        if self.agent.socket is self:
            self.agent.socket = None
        self.inbox.put_nowait(CLOSE)


class RunLog:
    def __init__(self) -> None:
        self.runs: dict[str, dict[str, Any]] = {}
        self.fail_start = False

    async def start(self, ctx: Any, *, session_id: str, prompt_version: str, kind: str) -> str:
        if self.fail_start:
            raise RuntimeError("db down")
        run_id = f"run-{len(self.runs) + 1}"
        self.runs[run_id] = {"session": session_id, "kind": kind, "status": "running"}
        return run_id

    async def finish(self, ctx: Any, run_id: str, **kw: Any) -> None:
        self.runs[run_id].update(kw)

    async def open_runs(self, ctx: Any, *, kind: str) -> list[tuple[str, str]]:
        return [
            (rid, r["session"])
            for rid, r in self.runs.items()
            if r["kind"] == kind and r["status"] == "running"
        ]


class Transcript:
    def __init__(self, turns: list[Any] | None = None) -> None:
        self.users: list[str] = []
        self.answers: list[dict[str, Any]] = []
        self.turns = turns or []
        self.fail_load = False

    async def record_user(self, ctx: Any, *, session_id: str, run_id: str, user_text: str) -> str:
        self.users.append(user_text)
        return "t1"

    async def record_answer(self, ctx: Any, **kw: Any) -> None:
        self.answers.append(kw)

    async def load(self, ctx: Any, session_id: str) -> list[Any]:
        if self.fail_load:
            raise RuntimeError("db down")
        return self.turns


def _later(minutes: float = 30) -> datetime:
    """A window that still holds `minutes` of budget past the after-window."""
    return datetime.now(UTC) + rn.GRACE + timedelta(minutes=minutes)


def _running(**kw: Any) -> Any:
    return replace(_row("running", sid=SID), gateway_ip=GW, **kw)


def _runner(
    agent: Agent,
    repo: FakeRepo | None = None,
    *,
    runlog: RunLog | None = None,
    transcript: Transcript | None = None,
    limits: CoderSettings | None = None,
    live_turns: dict[str, Any] | None = None,
) -> CoderRunner:
    deps = make_deps(repo=repo or FakeRepo([_running()]), limits=limits)
    return CoderRunner(
        deps,
        runlog=runlog or RunLog(),
        transcript=transcript or Transcript(),
        live_turns={} if live_turns is None else live_turns,
        connect=agent.connect,
        tick_s=0.01,
        # Long: a cancel must be answered, never waited out (a cap no longer drops answers).
        cancel_wait_s=30.0,
        load_timeout_s=0.1,
    )


async def _booted(runner: CoderRunner) -> CoderRunner:
    await runner.boot()
    return runner


def _events(live: rn.CoderTurn) -> list[dict[str, Any]]:
    return rn.frames_of(live)


def _types(live: rn.CoderTurn) -> list[str]:
    return [e["type"] for e in _events(live)]


async def _finish(live: rn.CoderTurn) -> None:
    assert live.task is not None
    with contextlib.suppress(asyncio.CancelledError):
        await asyncio.wait_for(live.task, 5)


async def _until(predicate: Any, wait_s: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + wait_s
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition never held")
        await asyncio.sleep(0.005)


# --- one turn ----------------------------------------------------------------------------


async def test_a_turn_runs_from_connect_to_close() -> None:
    agent = Agent()
    repo = FakeRepo([_running()])
    runlog, transcript = RunLog(), Transcript()
    live_turns: dict[str, Any] = {}
    runner = await _booted(
        _runner(agent, repo, runlog=runlog, transcript=transcript, live_turns=live_turns)
    )
    run_id, live = await runner.start_turn(OWNER, CHAT, "fix the bug", max_live=2)
    assert live_turns[run_id] is live and live.kind == "coder" and live.question == "fix the bug"
    await _finish(live)

    assert _types(live) == ["text_delta", "tool_call", "tool_result", "done"]
    assert _events(live)[-1]["stop_reason"] == "end_turn"
    assert runlog.runs[run_id]["status"] == "done" and runlog.runs[run_id]["kind"] == "coder"
    assert (
        transcript.users == ["fix the bug"] and transcript.answers[0]["assistant_text"] == "Done."
    )
    # The relay through the session's gateway, with its relay secret.
    assert agent.connects == [(f"ws://{GW}:8090/relay", Keys().secret(SID, 0))]
    assert agent.methods() == ["initialize", "session/new", "session/prompt"]
    # The prompt's id names the sequence the turn started after, recorded before it was sent.
    prompt = agent.prompt
    assert prompt is not None and prompt["params"]["sessionId"] == "ses_new"
    assert prompt["params"]["prompt"] == [{"type": "text", "text": "fix the bug"}]
    assert prompt["id"] == "prompt-2"
    events = [e for e, _ in repo.events]
    assert events.index("open_turn") < events.index("close_turn")
    row = repo.rows[SID]
    assert row.acp_session_id == "ses_new" and row.turn_start_seq is None
    assert repo.touched == [SID]
    await _until(lambda: run_id not in live_turns)
    assert runner.turns == {}


class Attach:
    def __init__(self, refuse: Exception | None = None, images: list[str] | None = None) -> None:
        self.refuse = refuse
        self.images = images or []
        self.rows: list[Any] = []
        self.bound: list[str] = []

    async def upload(self, row: Any) -> tuple[str, list[str]]:
        self.rows.append(row)
        if self.refuse is not None:
            raise self.refuse
        return "\n\nThe owner attached: /home/coder/uploads/a.txt", self.images

    async def bind(self, turn_id: str) -> None:
        self.bound.append(turn_id)


async def test_a_turn_s_files_reach_the_prompt_and_bind_to_its_message() -> None:
    agent = Agent()
    transcript = Transcript()
    runner = await _booted(_runner(agent, transcript=transcript))
    attach = Attach()
    _, live = await runner.start_turn(OWNER, CHAT, "read it", max_live=2, attach=attach)
    await _finish(live)
    assert [r.sid for r in attach.rows] == [SID]
    assert attach.bound == ["t1"]
    # The recorded message is the owner's words; the note rides only the prompt.
    assert transcript.users == ["read it"] and live.question == "read it"
    prompt = agent.prompt
    assert prompt is not None
    assert prompt["params"]["prompt"] == [
        {"type": "text", "text": "read it\n\nThe owner attached: /home/coder/uploads/a.txt"}
    ]


async def test_a_turn_s_images_follow_its_words_as_acp_image_blocks() -> None:
    agent = Agent()
    runner = await _booted(_runner(agent))
    attach = Attach(images=["UE5HMQ==", "UE5HMg=="])
    _, live = await runner.start_turn(OWNER, CHAT, "look", max_live=2, attach=attach)
    await _finish(live)
    assert agent.prompt is not None
    assert agent.prompt["params"]["prompt"] == [
        {"type": "text", "text": "look\n\nThe owner attached: /home/coder/uploads/a.txt"},
        {"type": "image", "mimeType": "image/png", "data": "UE5HMQ=="},
        {"type": "image", "mimeType": "image/png", "data": "UE5HMg=="},
    ]


async def test_a_prompt_past_one_acp_line_is_refused_before_the_turn_opens() -> None:
    agent = Agent()
    runlog = RunLog()
    runner = await _booted(_runner(agent, runlog=runlog))
    attach = Attach(images=["A" * (rn.LINE_CAP // 2), "A" * (rn.LINE_CAP // 2)])
    with pytest.raises(rn.TurnRefused) as exc:
        await runner.start_turn(OWNER, CHAT, "look", max_live=2, attach=attach)
    assert exc.value.status == 413
    assert runlog.runs == {} and runner.opening == set() and agent.prompt is None
    # Measured as sent: escaped non-ASCII counts six bytes a character.
    assert rn.prompt_fits("x" * 1000, [])
    assert not rn.prompt_fits("\u00e9" * (rn.LINE_CAP // 6), [])


async def test_a_file_the_sandbox_refuses_refuses_the_turn() -> None:
    agent = Agent()
    runlog = RunLog()
    runner = await _booted(_runner(agent, runlog=runlog))
    attach = Attach(CoderRefused(502, "the sandbox did not take a.txt: full"))
    with pytest.raises(rn.TurnRefused) as exc:
        await runner.start_turn(OWNER, CHAT, "read it", max_live=2, attach=attach)
    assert (exc.value.status, exc.value.detail) == (502, "the sandbox did not take a.txt: full")
    assert runlog.runs == {} and runner.opening == set()


async def test_a_second_turn_keeps_the_agent_s_session() -> None:
    agent = Agent()
    runner = await _booted(_runner(agent))
    _, live = await runner.start_turn(OWNER, CHAT, "one", max_live=2)
    await _finish(live)
    _, live = await runner.start_turn(OWNER, CHAT, "two", max_live=2)
    await _finish(live)
    assert agent.methods().count("initialize") == 1
    assert agent.methods().count("session/prompt") == 2


async def test_the_owner_s_mode_is_set_on_the_agent_before_every_prompt() -> None:
    agent = Agent()
    runner = await _booted(_runner(agent))
    _, live = await runner.start_turn(OWNER, CHAT, "plan it", max_live=2, mode="plan")
    await _finish(live)
    assert agent.methods() == ["initialize", "session/new", "session/set_mode", "session/prompt"]
    set_mode = agent.received[2]
    assert set_mode["params"] == {"sessionId": "ses_new", "modeId": "plan"}
    # Sent again on a known session: OpenCode keeps the mode in memory only.
    _, live = await runner.start_turn(OWNER, CHAT, "build it", max_live=2, mode="build")
    await _finish(live)
    assert agent.methods()[-2:] == ["session/set_mode", "session/prompt"]
    assert agent.mode == "build" and _events(live)[-1]["stop_reason"] == "end_turn"


async def test_a_refused_plan_mode_never_falls_through_to_a_building_turn() -> None:
    agent = Agent()
    agent.mode_error = {"code": -32602, "message": "Invalid mode"}
    runlog = RunLog()
    runner = await _booted(_runner(agent, runlog=runlog))
    run_id, live = await runner.start_turn(OWNER, CHAT, "plan it", max_live=2, mode="plan")
    await _finish(live)
    assert "session/prompt" not in agent.methods()
    assert _events(live)[-1] == {"type": "done", "stop_reason": "interrupted"}
    assert live.reason is not None and "plan mode" in live.reason
    assert runlog.runs[run_id]["status"] == "error"


async def test_a_refused_build_mode_still_runs_the_turn() -> None:
    agent = Agent()
    agent.mode_error = {"code": -32602, "message": "Invalid mode"}
    runner = await _booted(_runner(agent))
    _, live = await runner.start_turn(OWNER, CHAT, "go", max_live=2, mode="build")
    await _finish(live)
    assert agent.methods()[-1] == "session/prompt"
    assert _events(live)[-1]["stop_reason"] == "end_turn"


async def test_an_agent_gone_at_set_mode_interrupts_even_a_build_turn() -> None:
    agent = Agent()
    agent.mode_exits = True
    runner = await _booted(_runner(agent))
    _, live = await runner.start_turn(OWNER, CHAT, "go", max_live=2, mode="build")
    await _finish(live)
    assert "session/prompt" not in agent.methods()
    assert _events(live)[-1]["stop_reason"] == "interrupted"


async def test_an_unknown_mode_is_refused_before_the_turn_opens() -> None:
    runner = await _booted(_runner(Agent()))
    with pytest.raises(TurnRefused) as exc:
        await runner.start_turn(OWNER, CHAT, "x", max_live=2, mode="yolo")
    assert exc.value.status == 422


async def test_a_restarted_agent_resumes_the_session_when_advertised() -> None:
    agent = Agent(resume=True)
    runner = await _booted(_runner(agent, FakeRepo([_running(acp_session_id="ses_old")])))
    _, live = await runner.start_turn(OWNER, CHAT, "go on", max_live=2)
    await _finish(live)
    assert agent.methods() == ["initialize", "session/resume", "session/prompt"]
    resume = agent.received[1]["params"]
    assert resume == {"sessionId": "ses_old", "cwd": "/home/coder/work", "mcpServers": []}
    assert "Resumed" not in json.dumps(_events(live))


async def test_a_load_s_replay_is_consumed_outside_the_turn() -> None:
    agent = Agent(load=True)
    runner = await _booted(_runner(agent, FakeRepo([_running(acp_session_id="ses_old")])))
    _, live = await runner.start_turn(OWNER, CHAT, "go on", max_live=2)
    await _finish(live)
    assert agent.methods() == ["initialize", "session/load", "session/prompt"]
    texts = [e.get("text") for e in _events(live)]
    assert "old history" not in texts and "Done." in texts


@pytest.mark.parametrize("how", ["hangs", "fails", "capped"])
async def test_a_failed_load_takes_a_fresh_session_with_a_summary(
    how: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    agent = Agent(load=True)
    agent.load_hangs = how == "hangs"
    agent.load_fails = how == "fails"
    if how == "capped":
        agent.load_hangs = True
        agent.load_replay = [chunk(f"old {i}") for i in range(10)]
        monkeypatch.setattr(rn, "AcpConnection", functools.partial(rn.AcpConnection, max_frames=3))
    turns = [
        SimpleNamespace(role="user", content="first question"),
        SimpleNamespace(role="assistant", content="first answer"),
        SimpleNamespace(role="user", content="go on"),
    ]
    runner = await _booted(
        _runner(
            agent,
            FakeRepo([_running(acp_session_id="ses_old")]),
            transcript=Transcript(turns),
        )
    )
    _, live = await runner.start_turn(OWNER, CHAT, "go on", max_live=2)
    await _finish(live)
    methods = agent.methods()
    assert methods.index("session/load") < methods.index("session/new")
    assert methods.index("session/new") < methods.index("session/prompt")
    assert _events(live)[0]["text"] == rn.RESUMED_NOTE
    sent = agent.prompt["params"]["prompt"][0]["text"]  # type: ignore[index]
    assert "user: first question" in sent and "assistant: first answer" in sent
    assert sent.endswith("go on") and runner.deps.repo.rows[SID].acp_session_id == "ses_new"  # type: ignore[attr-defined]


async def test_a_summary_with_no_transcript_still_says_so() -> None:
    agent = Agent(load=True)
    agent.load_fails = True
    transcript = Transcript()
    transcript.fail_load = True
    runner = await _booted(
        _runner(agent, FakeRepo([_running(acp_session_id="ses_old")]), transcript=transcript)
    )
    _, live = await runner.start_turn(OWNER, CHAT, "go on", max_live=2)
    await _finish(live)
    assert "history is unavailable" in agent.prompt["params"]["prompt"][0]["text"]  # type: ignore[index]


async def test_a_session_new_with_no_id_interrupts_the_turn() -> None:
    agent = Agent()
    agent.new_result = {"sessionId": 5}
    runlog = RunLog()
    runner = await _booted(_runner(agent, runlog=runlog))
    run_id, live = await runner.start_turn(OWNER, CHAT, "x", max_live=2)
    await _finish(live)
    assert _events(live)[-1] == {"type": "done", "stop_reason": "interrupted"}
    assert runlog.runs[run_id]["status"] == "error"


@pytest.mark.parametrize(
    ("result", "status", "reason"),
    [
        ({"stopReason": "max_tokens"}, "done", "max_tokens"),
        ({"stopReason": "refusal"}, "done", "refusal"),
        ({"stopReason": "weird"}, "error", "weird"),
        ({}, "done", "end_turn"),
    ],
)
async def test_stop_reasons(result: dict[str, Any], status: str, reason: str) -> None:
    agent = Agent(on_prompt=lambda a, m: a.reply(m["id"], result))
    runlog = RunLog()
    runner = await _booted(_runner(agent, runlog=runlog))
    run_id, live = await runner.start_turn(OWNER, CHAT, "x", max_live=2)
    await _finish(live)
    assert runlog.runs[run_id]["status"] == status
    assert runlog.runs[run_id]["stop_reason"] == reason


async def test_updates_for_another_acp_session_are_ignored() -> None:
    def other(agent: Agent, msg: dict[str, Any]) -> None:
        agent.notify(chunk("not mine"), session="ses_other")
        agent.reply(msg["id"], {"stopReason": "end_turn"})

    runner = await _booted(_runner(Agent(on_prompt=other)))
    _, live = await runner.start_turn(OWNER, CHAT, "x", max_live=2)
    await _finish(live)
    assert _types(live) == ["done"]


async def test_a_session_that_stopped_before_the_prompt_is_interrupted() -> None:
    repo = FakeRepo([_running()])
    agent = Agent()
    runner = await _booted(_runner(agent, repo))
    original = repo.open_turn

    async def stopped(*a: Any, **kw: Any) -> int:
        repo.rows[SID] = replace(repo.rows[SID], state="stopped")
        return await original(*a, **kw)

    repo.open_turn = stopped  # type: ignore[method-assign]
    _, live = await runner.start_turn(OWNER, CHAT, "x", max_live=2)
    await _finish(live)
    assert _events(live)[-1]["stop_reason"] == "interrupted"
    assert "session/prompt" not in agent.methods()


# --- refusals ----------------------------------------------------------------------------


async def test_start_refusals() -> None:
    agent = Agent()
    runner = _runner(agent, FakeRepo([_running()]))
    with pytest.raises(TurnRefused) as info:
        await runner.start_turn(OWNER, CHAT, "x", max_live=2)
    assert info.value.status == 409  # not booted yet
    await runner.boot()
    with pytest.raises(TurnRefused) as info:
        await runner.start_turn(OWNER, "22222222-2222-2222-2222-222222222222", "x", max_live=2)
    assert info.value.status == 404
    with pytest.raises(TurnRefused) as info:
        await runner.start_turn(OWNER, CHAT, "x", max_live=0)
    assert info.value.status == 429
    runner.pending.add(SID)
    with pytest.raises(TurnRefused) as info:
        await runner.start_turn(OWNER, CHAT, "x", max_live=2)
    assert info.value.status == 409
    runner.pending.clear()
    other = CoderTurn(CHAT, SID)
    runner.live_turns["run-x"] = other
    with pytest.raises(TurnRefused) as info:
        await runner.start_turn(OWNER, CHAT, "x", max_live=2)
    assert info.value.status == 409 and "already running" in info.value.detail
    runner.live_turns.clear()
    stopped = _runner(agent, FakeRepo([_row("stopped", sid=SID)]))
    await stopped.boot()
    with pytest.raises(TurnRefused) as info:
        await stopped.start_turn(OWNER, CHAT, "x", max_live=2)
    assert info.value.status == 409 and "stopped" in info.value.detail
    # It points at the start action.
    assert f"/api/coder/sessions/{SID}/start" in info.value.detail
    for state, words in (("creating", "still starting"), ("lost", "lost")):
        other_state = _runner(agent, FakeRepo([_row(state, sid=SID)]))
        await other_state.boot()
        with pytest.raises(TurnRefused) as info:
            await other_state.start_turn(OWNER, CHAT, "x", max_live=2)
        assert info.value.status == 409 and words in info.value.detail


# --- stop, caps and budgets --------------------------------------------------------------


async def test_the_owner_s_stop_cancels_over_acp_and_aborts_completions() -> None:
    agent = Agent(on_prompt=Agent.hang)
    runlog = RunLog()
    runner = await _booted(_runner(agent, runlog=runlog))
    run_id, live = await runner.start_turn(OWNER, CHAT, "x", max_live=2)
    await _until(lambda: "tool_call" in _types(live))
    stream = asyncio.create_task(asyncio.sleep(30))
    runner.deps.registry.track_stream(SID, stream)
    live.cancel()
    await _finish(live)
    assert "session/cancel" in agent.methods()
    assert stream.cancelled()
    results = [e for e in _events(live) if e["type"] == "tool_result"]
    assert [(r["tool_call_id"], r["ok"], r["summary"]) for r in results] == [
        ("c1", False, "(interrupted)")
    ]
    assert _events(live)[-1] == {"type": "done", "stop_reason": "cancelled"}
    assert runlog.runs[run_id]["stop_reason"] == "cancelled"


async def test_the_completion_budget_refuses_and_ends_the_turn() -> None:
    agent = Agent(on_prompt=Agent.hang)
    runner = await _booted(_runner(agent, limits=CoderSettings(turn_max_completions=2)))
    run_id, live = await runner.start_turn(OWNER, CHAT, "x", max_live=2)
    await _until(lambda: SID in runner.turns and runner.turns[SID].acp_id is not None)
    # Asking costs nothing (a held `busy` retry is asked again and again); running does.
    for _ in range(5):
        assert runner.admit_completion(SID) is None
    runner.count_completion(SID)
    # Usage only feeds the meter: the charge was taken when the completion started.
    runner.on_usage(SID, {"small": True})
    assert runner.admit_completion(SID) is None
    runner.count_completion(SID)
    assert "budget" in (runner.admit_completion(SID) or "")
    await _finish(live)
    events = _events(live)
    assert events[-1]["stop_reason"] == "turn_budget"
    assert "_(The turn stopped at its time limit" in events[-2]["text"]
    assert "session/cancel" in agent.methods()
    # A session with no live turn gets only an after-window's few.
    assert runner.admit_completion("zzzzzzzzzzz") is None


async def test_the_minutes_budget_does_not_count_an_update_hold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(rn, "EXTEND_EVERY_S", 0.0)
    agent = Agent(on_prompt=Agent.hang)
    repo = FakeRepo([_running()])
    runner = await _booted(_runner(agent, repo, limits=CoderSettings(turn_max_minutes=1)))
    runner.holds.update = True
    _, live = await runner.start_turn(OWNER, CHAT, "x", max_live=2)
    # The first extension grants the budget as the prompt is sent; the next is the hold's.
    await _until(lambda: repo.events.count(("extend", SID)) >= 2)
    turn = runner.turns[SID]
    assert turn.counted_s == 0.0 and not live.done
    assert runner.hold_reason(SID) == "update"
    turn.max_seconds = 0.05
    runner.holds.update = False
    await _finish(live)
    assert _events(live)[-1]["stop_reason"] == "turn_budget"


async def test_the_frame_cap_truncates_the_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    def flood(agent: Agent, _msg: dict[str, Any]) -> None:
        for i in range(10):
            agent.notify(chunk(f"x{i}"))

    monkeypatch.setattr(rn, "AcpConnection", functools.partial(rn.AcpConnection, max_frames=3))
    runner = await _booted(_runner(Agent(on_prompt=flood)))
    _, live = await runner.start_turn(OWNER, CHAT, "x", max_live=2)
    await _finish(live)
    events = _events(live)
    assert events[-1]["stop_reason"] == "truncated"
    # The chat says why it stopped, after what it had said so far.
    note = events[-2]
    assert note["type"] == "text_delta" and note["text"].startswith("\n\n_(The turn stopped")


async def test_the_translated_cap_truncates_the_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    def chatty(agent: Agent, _msg: dict[str, Any]) -> None:
        agent.notify(chunk("y" * 500))

    monkeypatch.setattr(rn, "Translator", functools.partial(Translator, cap=100))
    runner = await _booted(_runner(Agent(on_prompt=chatty)))
    _, live = await runner.start_turn(OWNER, CHAT, "x", max_live=2)
    await _finish(live)
    assert _events(live)[-1]["stop_reason"] == "truncated"


async def test_an_agent_that_exits_or_a_relay_that_closes_interrupts() -> None:
    def exits(agent: Agent, _msg: dict[str, Any]) -> None:
        agent.emit({"relay": "exit", "code": 1, "stderr": "no model\n"}, acp_client.KIND_RELAY)

    runner = await _booted(_runner(Agent(on_prompt=exits)))
    _, live = await runner.start_turn(OWNER, CHAT, "x", max_live=2)
    await _finish(live)
    assert _events(live)[-1]["stop_reason"] == "interrupted"
    # Why, for the debug turn job: the agent's last words.
    assert live.reason == "AgentGone: the agent exited (code 1): no model"

    def closes(agent: Agent, _msg: dict[str, Any]) -> None:
        assert agent.socket is not None
        agent.socket.inbox.put_nowait(CLOSE)

    runner = await _booted(_runner(Agent(on_prompt=closes)))
    _, live = await runner.start_turn(OWNER, CHAT, "x", max_live=2)
    await _finish(live)
    assert _events(live)[-1]["stop_reason"] == "interrupted"


async def test_a_relay_that_cannot_be_reached_interrupts() -> None:
    agent = Agent()

    async def refused(url: str, secret: str) -> Any:
        raise OSError("connection refused")

    runlog = RunLog()
    runner = await _booted(_runner(agent, runlog=runlog))
    runner.connect = refused
    run_id, live = await runner.start_turn(OWNER, CHAT, "x", max_live=2)
    await _finish(live)
    assert _events(live) == [{"type": "done", "stop_reason": "interrupted"}]
    assert runlog.runs[run_id]["status"] == "error"


async def test_an_unexpected_failure_closes_the_turn_as_an_error() -> None:
    agent = Agent()

    async def broken(url: str, secret: str) -> Any:
        raise RuntimeError("bug")

    runner = await _booted(_runner(agent))
    runner.connect = broken
    _, live = await runner.start_turn(OWNER, CHAT, "x", max_live=2)
    await _finish(live)
    assert _events(live) == [{"type": "done", "stop_reason": "error"}]
    assert live.reason == "RuntimeError: bug"


async def test_a_compaction_step_folds_its_summary_into_one_row() -> None:
    agent = Agent(on_prompt=Agent.hang)
    runner = await _booted(_runner(agent))
    _, live = await runner.start_turn(OWNER, CHAT, "x", max_live=2)
    await _until(lambda: "tool_call" in _types(live))
    runner.count_completion(SID, compaction=True)
    # A title call beside it is not a step: the row stays open.
    runner.count_completion(SID, small=True)
    agent.notify(chunk("## Objective\n- ship it"))
    await asyncio.sleep(0.05)
    assert agent.prompt is not None
    agent.reply(agent.prompt["id"], {"stopReason": "end_turn"})
    await _finish(live)
    events = _events(live)
    texts = "".join(e["text"] for e in events if e["type"] == "text_delta")
    assert "Objective" not in texts
    calls = [e for e in events if e["type"] == "tool_call"]
    assert calls[-1] == {
        "type": "tool_call",
        "id": "jbrain-compaction-1",
        "name": "coder.compact",
        "arguments": {},
    }
    results = {e["tool_call_id"]: e for e in events if e["type"] == "tool_result"}
    folded = results["jbrain-compaction-1"]
    assert folded["ok"] is True and folded["summary"] == "## Objective\n- ship it"
    assert results["c1"]["summary"] == "(interrupted)"


async def test_a_step_past_the_call_cap_truncates_the_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = Agent(on_prompt=Agent.hang)
    runner = await _booted(_runner(agent))
    _, live = await runner.start_turn(OWNER, CHAT, "x", max_live=2)
    await _until(lambda: "tool_call" in _types(live))
    monkeypatch.setattr(tr, "MAX_CALLS_PER_TURN", 1)
    runner.count_completion(SID, compaction=True)
    await _finish(live)
    assert _events(live)[-1]["stop_reason"] == "truncated"


# --- what the model route asks -----------------------------------------------------------


async def test_usage_reaches_the_context_meter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rn, "context_window", lambda model: 65536)
    agent = Agent(on_prompt=Agent.hang)
    runner = await _booted(_runner(agent))
    _, live = await runner.start_turn(OWNER, CHAT, "x", max_live=2)
    await _until(lambda: "tool_call" in _types(live))
    runner.on_usage(SID, {"prompt_tokens": 1200, "completion_tokens": 40})
    runner.on_usage(SID, {"prompt_tokens": 9, "completion_tokens": 1, "small": True})
    runner.on_usage(SID, {"prompt_tokens": "x"})
    runner.on_usage("zzzzzzzzzzz", {"prompt_tokens": 1, "completion_tokens": 1})
    usage = [e for e in _events(live) if e["type"] == "usage"]
    assert len(usage) == 1
    assert usage[0]["input_tokens"] == 1200 and usage[0]["context_window"] == 65536
    live.cancel()
    await _finish(live)


async def test_a_subagent_streams_into_its_task_call_s_fan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(rn, "context_window", lambda model: 65536)

    def task(agent: Agent, _msg: dict[str, Any]) -> None:
        agent.notify(update("tool_call", toolCallId="t1", title="task", kind="think"))
        started = {"sessionUpdate": "subagent_started", "agent": "explore", "title": "look"}
        for session in (agent.session_id, "ses_other"):
            params = {"sessionId": session, "toolCallId": "t1", "child": "ses_c", "update": started}
            agent.emit({"jsonrpc": "2.0", "method": "_jbrain/subagent", "params": params})

    agent = Agent(on_prompt=task)
    runner = await _booted(_runner(agent))
    _, live = await runner.start_turn(OWNER, CHAT, "x", max_live=2)
    await _until(lambda: "subagent_progress" in _types(live))
    runner.on_usage(SID, {"prompt_tokens": 50, "completion_tokens": 5, "child": "ses_c"})
    runner.on_usage(SID, {"prompt_tokens": 50, "completion_tokens": 5, "child": "ses_unknown"})
    events = _events(live)
    # Only the turn's own session's notification counts, once.
    assert [e["type"] for e in events].count("subagent_spawned") == 1
    (used,) = [e for e in events if e["type"] == "subagent_usage"]
    assert (used["tool_call_id"], used["used"], used["context_window"]) == ("t1", 55, 65536)
    # A child's fill is its own row's, never the session's meter.
    assert "usage" not in _types(live)
    live.cancel()
    await _finish(live)


def test_context_window_is_the_jcode_slot_s_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    pool = SimpleNamespace(cap=lambda role: 131072)
    monkeypatch.setattr(cs.local_catalog, "pool_of", lambda model: pool)
    assert rn.context_window("m") == 131072
    monkeypatch.setattr(cs.local_catalog, "pool_of", lambda model: None)
    monkeypatch.setattr(cs.local_catalog, "context_window", lambda model: 32768)
    assert rn.context_window("m") == 32768


def test_small_helpers() -> None:
    assert rn.valid_acp_id("ses_1") == "ses_1"
    for bad in ("", "x" * 201, "a\nb", 5, None):
        assert rn.valid_acp_id(bad) is None
    assert rn.relay_url(_running()) == f"ws://{GW}:8090/relay"
    live = CoderTurn(CHAT, SID)
    live.detach()  # no task yet: nothing to stop
    live.emit(b'data: {"type":"text_delta","text":"a"}\n\n')
    live.emit(b"data: {broken\n\n")
    assert rn.frames_of(live) == [{"type": "text_delta", "text": "a"}]
    refused = TurnRefused(409, "no")
    assert (refused.status, refused.detail, str(refused)) == (409, "no", "no")


async def test_ws_connect_sends_the_relay_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    async def fake_connect(url: str, **kw: Any) -> str:
        seen.update(url=url, **kw)
        return "socket"

    monkeypatch.setattr(rn.websockets, "connect", fake_connect)
    assert await rn.ws_connect("ws://x/relay", "sek") == "socket"
    assert seen["additional_headers"] == {"X-Coder-Relay": "sek"}
    assert seen["max_size"] == acp_client.FRAME_CAP


async def test_holds() -> None:
    runner = _runner(Agent())
    # Until boot has run, every completion is held for the reattach.
    assert runner.hold_reason(SID) == "reattach"
    await runner.boot()
    assert runner.hold_reason(SID) is None
    runner.pending.add(SID)
    assert runner.hold_reason(SID) == "reattach"
    runner.holds.update = True
    assert runner.hold_reason(SID) == "update"


async def test_the_owner_sees_why_a_live_turn_is_held_and_since_when(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = Agent(on_prompt=Agent.hang)
    runner = await _booted(_runner(agent))
    # No live turn: nothing is held, whatever the box is doing.
    runner.holds.update = True
    assert runner.hold(SID) is None
    runner.holds.update = False
    _, live = await runner.start_turn(OWNER, CHAT, "x", max_live=2)
    await _until(lambda: SID in runner.turns)
    assert runner.hold(SID) is None
    # `busy` is what the model route answered: held from the first of a run of them.
    runner.note_busy(SID)
    first = runner.hold(SID)
    assert first is not None and first["reason"] == "busy"
    runner.note_busy(SID)
    assert runner.hold(SID) == first
    # A completion the model began answering ends it.
    runner.count_completion(SID)
    assert runner.hold(SID) is None
    # A busy the gateway stopped retrying is over.
    runner.note_busy(SID)
    monkeypatch.setattr(rn, "BUSY_FRESH_S", -1.0)
    assert runner.hold(SID) is None
    monkeypatch.setattr(rn, "BUSY_FRESH_S", 15.0)
    # An update outranks it, from when it was first seen, kept while it lasts.
    before = datetime.now(UTC)
    runner.holds.update = True
    update = runner.hold(SID)
    assert update is not None and update["reason"] == "update"
    assert datetime.fromisoformat(update["since"]) >= before
    runner.holds.update = True
    assert runner.hold(SID) == update
    runner.holds.update = False
    assert runner.holds.update_since is None
    live.cancel()
    await _finish(live)
    assert runner.hold(SID) is None


async def test_a_pending_reattach_is_a_hold_from_boot() -> None:
    runner = await _booted(_runner(Agent()))
    runner.pending.add(SID)
    held = runner.hold(SID)
    assert held is not None and held["reason"] == "reattach"
    assert runner.booted_at is not None and held["since"] == runner.booted_at.isoformat()


async def test_the_update_watch_keeps_what_it_knew_on_a_failed_read() -> None:
    runner = _runner(Agent())
    answers: list[Any] = [True, RuntimeError("supervisor down"), False]
    seen: list[bool] = []

    async def running() -> bool:
        answer = answers.pop(0) if answers else False
        if isinstance(answer, Exception):
            seen.append(runner.holds.update)
            raise answer
        return answer

    task = asyncio.create_task(runner.watch_updates(running, poll_s=0.001))
    await _until(lambda: not answers)
    await _until(lambda: runner.holds.update is False)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert seen == [True]


# --- an api restart ----------------------------------------------------------------------


async def test_a_turn_survives_an_api_restart() -> None:
    agent = Agent(on_prompt=Agent.hang)
    repo = FakeRepo([_running()])
    runlog = RunLog()
    first = await _booted(_runner(agent, repo, runlog=runlog))
    old_run, live = await first.start_turn(OWNER, CHAT, "long job", max_live=2)
    await _until(lambda: "tool_call" in _types(live))

    # The lifespan's shutdown: the local task stops; the ACP turn goes on.
    tasks = first.detach_all()
    await asyncio.gather(*tasks, return_exceptions=True)
    assert "session/cancel" not in agent.methods()
    assert runlog.runs[old_run]["status"] == "running"
    row = repo.rows[SID]
    assert row.turn_start_seq is not None and row.turn_open_until is not None
    start_seq = row.turn_start_seq

    # The sandbox keeps working while no api is attached.
    agent.notify(chunk(" more"))
    agent.notify(update("tool_call_update", toolCallId="c1", status="completed"))

    # The next api process.
    live_turns: dict[str, Any] = {}
    second = _runner(agent, repo, runlog=runlog, live_turns=live_turns)
    await second.boot()
    assert second.hold_reason(SID) == "reattach" or SID in second.turns
    await _until(lambda: SID in second.turns)
    turn = second.turns[SID]
    assert turn.run_id != old_run and live_turns[turn.run_id] is turn.live
    assert runlog.runs[old_run]["stop_reason"] == "resumed"
    assert second.hold_reason(SID) is None
    await _until(lambda: "tool_result" in _types(turn.live))
    # The whole turn was replayed into the fresh accumulator.
    texts = [e.get("text") for e in _events(turn.live) if e["type"] == "text_delta"]
    # Prose after a tool call starts its own paragraph (`acp_translate`).
    assert texts == ["Working", "\n\n more"]
    # OpenCode answers the same prompt id the first process sent.
    assert agent.prompt is not None and agent.prompt["id"] == f"prompt-{start_seq}"
    agent.reply(agent.prompt["id"], {"stopReason": "end_turn"})
    await _finish(turn.live)
    assert _events(turn.live)[-1] == {"type": "done", "stop_reason": "end_turn"}
    assert runlog.runs[turn.run_id]["status"] == "done"
    assert repo.rows[SID].turn_start_seq is None


async def test_a_restarted_relay_means_the_turn_is_gone() -> None:
    agent = Agent()
    repo = FakeRepo(
        [_running(turn_start_seq=40, acp_session_id="ses_new", turn_open_until=_later())]
    )
    runlog = RunLog()
    runner = _runner(agent, repo, runlog=runlog)
    await runner.boot()
    await _until(lambda: any(r.get("stop_reason") == "interrupted" for r in runlog.runs.values()))
    assert ("close_turn", SID) in repo.events


async def test_a_failed_reattach_closes_the_turn_window() -> None:
    agent = Agent()
    repo = FakeRepo(
        [_running(turn_start_seq=4, acp_session_id="ses_new", turn_open_until=_later())]
    )
    runlog = RunLog()
    runlog.fail_start = True
    runner = _runner(agent, repo, runlog=runlog)
    await runner.boot()
    await _until(lambda: not runner.pending)
    assert ("close_turn", SID) in repo.events and runner.turns == {}


async def test_boot_survives_a_failed_scan() -> None:
    repo = FakeRepo([_running()])

    async def broken() -> list[Any]:
        raise RuntimeError("db down")

    repo.sweep_rows = broken  # type: ignore[method-assign]
    runner = _runner(Agent(), repo)
    await runner.boot()
    assert runner.booted and runner.pending == set()


async def test_boot_skips_rows_without_a_live_turn() -> None:
    repo = FakeRepo([_running(), replace(_row("stopped", sid="stoppedsid1"), turn_start_seq=3)])
    runner = _runner(Agent(), repo)
    await runner.boot()
    assert runner.pending == set() and runner.background == set()


async def test_detach_all_cancels_pending_reattaches() -> None:
    agent = Agent()
    repo = FakeRepo(
        [_running(turn_start_seq=4, acp_session_id="ses_new", turn_open_until=_later())]
    )
    runner = _runner(agent, repo)
    gate = asyncio.Event()
    original = runner.runlog.open_runs

    async def slow(*a: Any, **kw: Any) -> Any:
        await gate.wait()
        return await original(*a, **kw)

    runner.runlog.open_runs = slow  # type: ignore[method-assign]
    await runner.boot()
    background = list(runner.background)
    assert runner.detach_all() == []
    await asyncio.gather(*background, return_exceptions=True)
    assert all(t.cancelled() for t in background)


async def test_the_sweep_closes_coder_runs_with_no_turn() -> None:
    agent = Agent(on_prompt=Agent.hang)
    runlog = RunLog()
    runner = await _booted(_runner(agent, runlog=runlog))
    live_run, live = await runner.start_turn(OWNER, CHAT, "x", max_live=2)
    await _until(lambda: "tool_call" in _types(live))
    stale = await runlog.start(None, session_id=CHAT, prompt_version="coder-1", kind="coder")
    jerv = await runlog.start(None, session_id=CHAT, prompt_version="v", kind="agent")
    runner.pending.add("other")
    assert await runner.sweep() == 0
    runner.pending.clear()
    # A run still being opened is not closed under it.
    starting = await runlog.start(None, session_id=CHAT, prompt_version="coder-1", kind="coder")
    runner.starting.add(starting)
    assert await runner.sweep() == 1
    assert runlog.runs[stale]["stop_reason"] == "interrupted"
    assert runlog.runs[live_run]["status"] == "running"
    assert runlog.runs[jerv]["status"] == "running"
    assert runlog.runs[starting]["status"] == "running"
    live.cancel()
    await _finish(live)


async def test_a_turn_s_end_is_set_once() -> None:
    runner = _runner(Agent())
    turn = rn._Turn(
        sid=SID,
        session_id=CHAT,
        owner_id=OWNER,
        run_id="r",
        live=CoderTurn(CHAT, SID),
        model="m",
        max_completions=1,
        max_seconds=1.0,
    )
    runner._end(turn, "first")
    runner._end(turn, "second")
    assert turn.end_reason == "first"


# --- review fixes: concurrency, the agent cache, the after-window, reattach budgets --------


async def test_two_owner_messages_at_once_start_one_turn() -> None:
    agent = Agent(on_prompt=Agent.hang)
    runner = await _booted(_runner(agent))
    gate = asyncio.Event()
    original = runner.deps.limits

    async def slow_limits() -> Any:
        await gate.wait()
        return await original()

    runner.deps.limits = slow_limits  # type: ignore[method-assign]
    first = asyncio.create_task(runner.start_turn(OWNER, CHAT, "one", max_live=2))
    await _until(lambda: SID in runner.opening)
    with pytest.raises(TurnRefused) as info:
        await runner.start_turn(OWNER, CHAT, "two", max_live=2)
    assert info.value.status == 409 and "already running" in info.value.detail
    gate.set()
    _, live = await first
    assert runner.opening == set()
    await _until(lambda: "tool_call" in _types(live))
    live.cancel()
    await _finish(live)
    assert agent.methods().count("session/prompt") == 1


async def test_an_opening_turn_counts_toward_the_live_limit() -> None:
    runner = await _booted(_runner(Agent()))
    runner.opening.add("othersid123")
    with pytest.raises(TurnRefused) as info:
        await runner.start_turn(OWNER, CHAT, "x", max_live=1)
    assert info.value.status == 429


async def test_a_restarted_relay_is_initialized_again_whatever_its_generation() -> None:
    # The agent generation restarts at 1 with the relay: only the relay's boot nonce tells
    # a fresh relay from the one this process initialized.
    agent = Agent()
    runner = await _booted(_runner(agent))
    _, live = await runner.start_turn(OWNER, CHAT, "one", max_live=2)
    await _finish(live)
    agent.boot = "boot-2"
    _, live = await runner.start_turn(OWNER, CHAT, "two", max_live=2)
    await _finish(live)
    assert agent.methods().count("initialize") == 2


async def test_an_interrupted_turn_forgets_the_agent_s_session() -> None:
    def exits(agent: Agent, _msg: dict[str, Any]) -> None:
        agent.emit({"relay": "exit", "code": 1}, acp_client.KIND_RELAY)

    agent = Agent(on_prompt=exits)
    runner = await _booted(_runner(agent))
    _, live = await runner.start_turn(OWNER, CHAT, "one", max_live=2)
    await _finish(live)
    assert SID not in runner.agents
    agent.on_prompt = Agent.answer
    _, live = await runner.start_turn(OWNER, CHAT, "two", max_live=2)
    await _finish(live)
    assert agent.methods().count("initialize") == 2


async def test_an_unanswered_resume_falls_back_to_a_fresh_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(rn, "RPC_TIMEOUT_S", 0.05)
    agent = Agent(resume=True)
    agent.resume_hangs = True
    runner = await _booted(_runner(agent, FakeRepo([_running(acp_session_id="ses_old")])))
    _, live = await runner.start_turn(OWNER, CHAT, "go on", max_live=2)
    await _finish(live)
    assert agent.methods() == ["initialize", "session/resume", "session/new", "session/prompt"]
    assert _events(live)[-1]["stop_reason"] == "end_turn"


async def test_an_unanswered_resume_falls_back_to_load_when_advertised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(rn, "RPC_TIMEOUT_S", 0.05)
    agent = Agent(resume=True, load=True)
    agent.resume_hangs = True
    runner = await _booted(_runner(agent, FakeRepo([_running(acp_session_id="ses_old")])))
    _, live = await runner.start_turn(OWNER, CHAT, "go on", max_live=2)
    await _finish(live)
    assert agent.methods() == ["initialize", "session/resume", "session/load", "session/prompt"]


async def test_the_sweep_waits_for_boot() -> None:
    runlog = RunLog()
    runner = _runner(Agent(), runlog=runlog)
    stale = await runlog.start(None, session_id=CHAT, prompt_version="coder-1", kind="coder")
    assert await runner.sweep() == 0
    assert runlog.runs[stale]["status"] == "running"
    await runner.boot()
    assert await runner.sweep() == 1


async def test_a_normal_end_leaves_its_streams_and_a_cut_one_aborts_them() -> None:
    runner = await _booted(_runner(Agent()))
    title = asyncio.create_task(asyncio.sleep(30))
    _, live = await runner.start_turn(OWNER, CHAT, "x", max_live=2)
    runner.deps.registry.track_stream(SID, title)
    await _finish(live)
    # OpenCode's title call finishes inside the after-window.
    assert not title.done()
    title.cancel()

    agent = Agent(on_prompt=Agent.hang)
    runner = await _booted(_runner(agent))
    _, live = await runner.start_turn(OWNER, CHAT, "x", max_live=2)
    await _until(lambda: "tool_call" in _types(live))
    stream = asyncio.create_task(asyncio.sleep(30))
    runner.deps.registry.track_stream(SID, stream)
    agent.emit({"relay": "exit", "code": 1}, acp_client.KIND_RELAY)
    await _finish(live)
    await asyncio.sleep(0)
    assert stream.cancelled()


async def test_the_after_window_is_bounded_in_count_and_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = FakeRepo([_running()])
    runner = await _booted(_runner(Agent(), repo))

    async def broken(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("db down")

    # The row's close failing leaves its long window; the runner's own bound still holds.
    repo.close_turn = broken  # type: ignore[method-assign]
    _, live = await runner.start_turn(OWNER, CHAT, "x", max_live=2)
    await _finish(live)
    for _ in range(rn.GRACE_COMPLETIONS):
        assert runner.admit_completion(SID) is None
        runner.count_completion(SID)
    assert runner.admit_completion(SID) == "this turn is over"
    # And in time: past the deadline nothing more is admitted, whatever is left.
    runner.grace[SID] = rn._Grace(deadline=0.0, left=3)
    assert runner.admit_completion(SID) == "this turn is over"
    # A new turn drops the window.
    _, live = await runner.start_turn(OWNER, CHAT, "y", max_live=2)
    await _finish(live)
    assert runner.grace[SID].left == rn.GRACE_COMPLETIONS


async def test_an_after_window_from_before_a_restart_gets_the_same_few() -> None:
    runner = await _booted(_runner(Agent()))
    long_ago = time.monotonic() - rn.GRACE_TOMBSTONE_S - 1
    runner.grace["stalesid123"] = rn._Grace(deadline=long_ago, left=0)
    # A window that only just ran out stays, so its session gets no fresh allowance.
    runner.grace["recentsid12"] = rn._Grace(deadline=time.monotonic() - 1, left=0)
    for _ in range(rn.GRACE_COMPLETIONS):
        assert runner.admit_completion(SID) is None
        runner.count_completion(SID)
    assert runner.admit_completion(SID) == "this turn is over"
    # Expired windows are dropped as new ones open; a session with none is not charged.
    assert "stalesid123" not in runner.grace
    assert runner.admit_completion("recentsid12") == "this turn is over"
    runner.count_completion("zzzzzzzzzzz")
    assert "zzzzzzzzzzz" not in runner.grace


async def test_a_turn_detached_before_its_prompt_was_sent_is_closed_not_waited_on() -> None:
    agent = Agent()
    repo = FakeRepo([_running()])
    runlog = RunLog()
    first = await _booted(_runner(agent, repo, runlog=runlog))
    sent = asyncio.Event()
    original_send = RelaySocket.send

    async def stall_prompt(self: RelaySocket, message: str | bytes) -> None:
        if b"session/prompt" in (message if isinstance(message, bytes) else message.encode()):
            sent.set()
            await asyncio.sleep(30)
        await original_send(self, message)

    RelaySocket.send = stall_prompt  # type: ignore[method-assign]
    try:
        old_run, live = await first.start_turn(OWNER, CHAT, "x", max_live=2)
        await asyncio.wait_for(sent.wait(), 5)
        await asyncio.gather(*first.detach_all(), return_exceptions=True)
    finally:
        RelaySocket.send = original_send  # type: ignore[method-assign]
    assert agent.prompt is None
    row = repo.rows[SID]
    assert row.turn_start_seq is not None
    # Opened with the after-window only: no budget was granted before the prompt.
    assert row.turn_open_until is not None
    assert row.turn_open_until <= datetime.now(UTC) + rn.GRACE

    connects = len(agent.connects)
    second = _runner(agent, repo, runlog=runlog)
    await second.boot()
    await _until(lambda: not second.pending)
    assert len(agent.connects) == connects and second.turns == {}
    assert runlog.runs[old_run]["stop_reason"] == "interrupted"
    assert repo.rows[SID].turn_start_seq is None


async def test_a_reattached_turn_keeps_only_the_minutes_it_had_left() -> None:
    agent = Agent(on_prompt=Agent.hang)
    repo = FakeRepo([_running()])
    runlog = RunLog()
    first = await _booted(_runner(agent, repo, runlog=runlog))
    _, live = await first.start_turn(OWNER, CHAT, "x", max_live=2)
    await _until(lambda: "tool_call" in _types(live))
    await asyncio.gather(*first.detach_all(), return_exceptions=True)
    # As if most of the hour had passed before the restart.
    repo.rows[SID] = replace(repo.rows[SID], turn_open_until=_later(minutes=5))
    second = _runner(agent, repo, runlog=runlog)
    await second.boot()
    await _until(lambda: SID in second.turns)
    assert 280 < second.turns[SID].max_seconds <= 300
    second.turns[SID].live.cancel()
    await _finish(second.turns[SID].live)


async def test_the_turns_plan_is_stored_with_its_answer() -> None:
    def planned(agent: Agent, msg: dict[str, Any]) -> None:
        agent.notify(update("plan", entries=[{"content": "fix", "status": "completed"}]))
        agent.notify(chunk("Done."))
        agent.reply(msg["id"], {"stopReason": "end_turn"})

    transcript = Transcript()
    runner = await _booted(_runner(Agent(on_prompt=planned), transcript=transcript))
    _, live = await runner.start_turn(OWNER, CHAT, "x", max_live=2)
    await _finish(live)
    assert transcript.answers[0]["plan"] == [
        {"content": "fix", "status": "completed", "priority": "medium"}
    ]
