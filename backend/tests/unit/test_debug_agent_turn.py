"""`POST /api/debug/agent/turn` (FIGURE_TOOL_PLAN F0/F4): one Jerv turn as the owner,
through the PWA's own `/chat`, as a job.

The chat handler, the sessions repo and the attachment store are faked: what is under test
is the route's own contract — the token gate, the narrow agent door, the checks on attached
images, a new chat kept out of memory, and a job that waits for the turn and reports it.
"""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass, field
from typing import Any, cast

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from jbrain.api import agent as agent_api
from jbrain.api import chat_attachments, debug
from tests.unit.test_debug_api import _auth, _state, debug_client  # noqa: F401 - fixture
from tests.unit.test_debug_coder_smoke import _poll

OWNER = "00000000-0000-4000-8000-0000000000aa"
PNG = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode()


@dataclass
class _Info:
    id: str
    agent: str
    origin: str | None = "debug"
    domain_scopes: tuple[str, ...] = ()


@dataclass
class _Sessions:
    rows: dict[str, _Info] = field(default_factory=dict)
    created: list[dict[str, Any]] = field(default_factory=list)

    async def get(self, ctx: Any, session_id: str) -> _Info | None:
        return self.rows.get(session_id)

    deleted: list[str] = field(default_factory=list)

    async def create(self, ctx: Any, **kw: Any) -> _Info:
        self.created.append({"principal": ctx.principal_id, **kw})
        info = _Info(id=f"s{len(self.created)}", agent=kw["agent"], origin=kw["origin"])
        self.rows[info.id] = info
        return info

    async def delete(self, ctx: Any, session_id: str) -> None:
        self.deleted.append(session_id)
        self.rows.pop(session_id, None)


class _Acc:
    stop_reason = "end_turn"
    answer_text = "Here is your card."

    def tool_steps(self) -> list[dict[str, Any]]:
        return [{"name": "canvas"}, {"name": "canvas"}]


@dataclass
class _Live:
    task: Any
    acc: _Acc

    def cancel(self) -> None:  # the app's shutdown cancels every live turn
        self.task.cancel()


@dataclass
class _Attachments:
    removed: list[str] = field(default_factory=list)

    async def remove(self, ctx: Any, attachment_id: str) -> str:
        self.removed.append(attachment_id)
        return attachment_id


class _Resp:
    headers = {"X-Run-Id": "run-1"}


@pytest.fixture
def wired(
    debug_client: tuple[TestClient, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[TestClient, str, _Sessions, list[dict[str, Any]], list[tuple[bytes, str]]]:
    client, key = debug_client
    sessions = _Sessions()
    chats: list[dict[str, Any]] = []
    stored: list[tuple[bytes, str]] = []

    async def owner(maker: Any) -> str:
        return OWNER

    async def chat(request: Any, principal: Any, body: Any) -> _Resp:
        chats.append(
            {
                "principal": principal,
                "body": body,
                "spoke": agent_api.owner_spoke(request, body, cast(Any, _Info("s", "jerv", "pwa"))),
            }
        )

        async def _turn() -> None:
            await asyncio.sleep(0.01)

        request.app.state.live_turns["run-1"] = _Live(asyncio.create_task(_turn()), _Acc())
        return _Resp()

    async def store(repo, blobs, owner_ctx, info, data, filename, media_type):  # noqa: ANN001,ANN202
        stored.append((data, media_type))
        return type("A", (), {"id": f"att{len(stored)}"})()

    monkeypatch.setattr(debug, "owner_principal_id", owner)
    monkeypatch.setattr(agent_api, "get_agent_sessions", lambda request: sessions)
    attachments = _Attachments()
    monkeypatch.setattr(agent_api, "get_turn_attachments", lambda request: attachments)
    monkeypatch.setattr(agent_api, "chat", chat)
    monkeypatch.setattr(chat_attachments, "store_attachment", store)
    _state(client).live_turns = {}
    return client, key, sessions, chats, stored


def test_needs_a_token_and_is_advertised(wired) -> None:  # noqa: ANN001
    client, key, _, chats, _ = wired
    assert client.post("/api/debug/agent/turn", json={"message": "hi"}).status_code == 401
    assert not chats
    scopes = client.get("/api/debug/whoami", headers=_auth(key)).json()["scopes"]
    assert "agent.turn" in scopes


def test_a_new_chat_runs_the_turn_as_the_owner_and_reports_it(wired) -> None:  # noqa: ANN001
    client, key, sessions, chats, _ = wired
    r = client.post(
        "/api/debug/agent/turn",
        json={"message": "Compare these plans", "title": "Figure test 2"},
        headers=_auth(key),
    )
    assert r.status_code == 202
    # A new chat in the owner's list, kept out of memory.
    # A chat of its own, marked and titled so the owner can tell it from his.
    assert sessions.created == [
        {
            "principal": OWNER,
            "domain_scopes": [],
            "title": "Debug · Figure test 2",
            "agent": "jerv",
            "origin": "debug",
        }
    ]
    assert chats[0]["principal"].id == OWNER and chats[0]["principal"].kind == "owner"
    # Runs as the owner, but its words are never the owner's: no JControl / JStream reveal,
    # no typing his words without a card, no JStream later-turn confirm.
    assert chats[0]["spoke"] is False
    assert chats[0]["body"].message == "Compare these plans"
    status = _poll(client, key, r.json()["job_id"])
    assert status["status"] == "done", status
    assert status["result"] == {
        "session_id": "s1",
        "run_id": "run-1",
        "stop_reason": "end_turn",
        "answer": "Here is your card.",
        "tools": ["canvas", "canvas"],
        "attachment_ids": [],
    }


def test_continues_only_a_debug_chat_of_jerv(wired) -> None:  # noqa: ANN001
    client, key, sessions, chats, _ = wired
    sessions.rows["mine"] = _Info("mine", "jerv")
    sessions.rows["other"] = _Info("other", "curator")
    sessions.rows["owners"] = _Info("owners", "jerv", origin="pwa")
    sessions.rows["panel"] = _Info("panel", "jerv", origin="panel")
    r = client.post(
        "/api/debug/agent/turn",
        json={"message": "move it", "session_id": "mine"},
        headers=_auth(key),
    )
    assert r.status_code == 202 and chats[0]["body"].session_id == "mine"
    assert not sessions.created
    _poll(client, key, r.json()["job_id"])
    for sid in ("other", "owners", "panel", "missing"):
        r = client.post(
            "/api/debug/agent/turn", json={"message": "x", "session_id": sid}, headers=_auth(key)
        )
        assert r.status_code == 404
    assert len(chats) == 1


def test_only_jerv(wired) -> None:  # noqa: ANN001
    client, key, sessions, chats, _ = wired
    r = client.post(
        "/api/debug/agent/turn", json={"message": "x", "agent": "curator"}, headers=_auth(key)
    )
    assert r.status_code == 422 and not chats and not sessions.created


def test_images_are_attached_to_the_turn(wired) -> None:  # noqa: ANN001
    client, key, _, chats, stored = wired
    r = client.post(
        "/api/debug/agent/turn",
        json={
            "message": "number the ornaments",
            "images": [{"media_type": "image/png", "data_b64": PNG}],
        },
        headers=_auth(key),
    )
    assert r.status_code == 202
    assert stored == [(base64.b64decode(PNG), "image/png")]
    assert chats[0]["body"].attachment_ids == ["att1"]


@pytest.mark.parametrize(
    ("image", "status"),
    [
        ({"media_type": "application/pdf", "data_b64": PNG}, 415),
        ({"media_type": "image/svg+xml", "data_b64": PNG}, 415),
        ({"media_type": "image/png", "data_b64": "not base64!"}, 422),
        (
            {
                "media_type": "image/png",
                "data_b64": base64.b64encode(b"x" * (debug.DEBUG_IMAGE_BYTES + 1)).decode(),
            },
            413,
        ),
        # Bounded before decoding: a body this big is never decoded at all.
        ({"media_type": "image/png", "data_b64": "A" * (debug._DEBUG_IMAGE_B64 + 4)}, 422),
    ],
)
def test_bad_images_are_refused_before_anything_is_made(wired, image, status) -> None:  # noqa: ANN001
    client, key, sessions, chats, stored = wired
    r = client.post(
        "/api/debug/agent/turn", json={"message": "x", "images": [image]}, headers=_auth(key)
    )
    assert r.status_code == status
    assert not (sessions.created or chats or stored)


def test_a_refused_turn_is_the_pwa_answer_and_leaves_no_empty_chat(wired, monkeypatch) -> None:  # noqa: ANN001
    client, key, sessions, _, _ = wired

    async def full(request: Any, principal: Any, body: Any) -> None:
        raise HTTPException(status_code=429, detail="too many live turns")

    monkeypatch.setattr(agent_api, "chat", full)
    r = client.post("/api/debug/agent/turn", json={"message": "x"}, headers=_auth(key))
    assert r.status_code == 429
    assert sessions.deleted == ["s1"] and not sessions.rows


def test_one_debug_turn_at_a_time(wired, monkeypatch) -> None:  # noqa: ANN001
    client, key, sessions, chats, _ = wired

    class _Running:  # a turn's task that has not finished
        def done(self) -> bool:
            return False

    _state(client).debug_agent_turns = {_Running()}
    r = client.post("/api/debug/agent/turn", json={"message": "x"}, headers=_auth(key))
    assert r.status_code == 409
    assert not (chats or sessions.created)


def test_a_turn_that_never_went_live_reports_an_error(wired, monkeypatch) -> None:  # noqa: ANN001
    client, key, _, _, _ = wired

    async def lost(request: Any, principal: Any, body: Any) -> _Resp:
        return _Resp()

    monkeypatch.setattr(agent_api, "chat", lost)
    r = client.post("/api/debug/agent/turn", json={"message": "x"}, headers=_auth(key))
    status = _poll(client, key, r.json()["job_id"])
    assert status["result"]["stop_reason"] == "error" and status["result"]["tools"] == []


def test_the_owner_s_own_words_still_count(monkeypatch) -> None:  # noqa: ANN001
    from types import SimpleNamespace

    body = agent_api.ChatRequest(session_id="s", message="open JControl")
    his = cast(Any, _Info("s", "jerv", "pwa"))
    plain = cast(Any, SimpleNamespace(state=SimpleNamespace()))
    assert agent_api.owner_spoke(plain, body, his)
    marked = cast(Any, SimpleNamespace(state=SimpleNamespace(debug_turn=True)))
    assert not agent_api.owner_spoke(marked, body, his)


def test_the_owner_typing_in_a_debug_chat_does_not_count_either() -> None:
    # The gates read the replayed history, where the token holder's turns sit as `user`.
    from types import SimpleNamespace

    body = agent_api.ChatRequest(session_id="s", message="yes, confirm")
    plain = cast(Any, SimpleNamespace(state=SimpleNamespace()))
    assert not agent_api.owner_spoke(plain, body, cast(Any, _Info("s", "jerv", "debug")))


def test_the_slot_is_held_before_the_first_await(wired, monkeypatch) -> None:  # noqa: ANN001
    client, key, _, _, _ = wired
    seen: list[int] = []

    async def owner(maker: Any) -> str:
        seen.append(len(_state(client).debug_agent_turns))
        return OWNER

    monkeypatch.setattr(debug, "owner_principal_id", owner)
    r = client.post("/api/debug/agent/turn", json={"message": "x"}, headers=_auth(key))
    assert r.status_code == 202 and seen == [1]


def test_a_crashed_first_turn_leaves_no_chat(wired, monkeypatch) -> None:  # noqa: ANN001
    client, key, sessions, _, _ = wired

    async def boom(request: Any, principal: Any, body: Any) -> _Resp:
        raise RuntimeError("blob store down")

    monkeypatch.setattr(agent_api, "chat", boom)
    with pytest.raises(RuntimeError):
        client.post("/api/debug/agent/turn", json={"message": "x"}, headers=_auth(key))
    assert sessions.deleted == ["s1"]
    assert not _state(client).debug_agent_turns


def test_a_refused_turn_in_a_continued_chat_takes_its_photos_back(wired, monkeypatch) -> None:  # noqa: ANN001
    client, key, sessions, _, _ = wired
    sessions.rows["d1"] = _Info("d1", "jerv")

    async def busy(request: Any, principal: Any, body: Any) -> _Resp:
        raise HTTPException(status_code=409, detail="chat busy")

    monkeypatch.setattr(agent_api, "chat", busy)
    image = {"filename": "a.png", "media_type": "image/png", "data_b64": PNG}
    r = client.post(
        "/api/debug/agent/turn",
        json={"message": "x", "session_id": "d1", "images": [image, image]},
        headers=_auth(key),
    )
    assert r.status_code == 409
    attachments = cast(_Attachments, agent_api.get_turn_attachments(cast(Any, None)))
    assert attachments.removed == ["att1", "att2"]
    assert sessions.deleted == [] and "d1" in sessions.rows
