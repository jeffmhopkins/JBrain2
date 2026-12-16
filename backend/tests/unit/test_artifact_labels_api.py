"""The Artifacts panel's label routes and the per-turn named-artifacts block, with the repo
faked (its RLS is `test_artifact_labels_rls`)."""

from dataclasses import replace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from jbrain.agent.artifact_labels import Label, LabelConflict
from jbrain.agent.transcript_store import TurnRecord
from jbrain.db.session import SessionContext
from jbrain.llm import UserMessage
from tests.unit.test_agent_api import (  # noqa: F401
    FakeAgentSessions,
    FakeAuthRepo,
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


class FakeLabelRepo:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], Label] = {}
        self.calls: list[dict[str, Any]] = []

    async def session_context(self, ctx: SessionContext, session_id: str):  # type: ignore[no-untyped-def]
        return None if session_id == "ghost" else (ctx, "general")

    async def list(self, ctx: SessionContext, session_id: str) -> list[Label]:
        return [lb for (sid, _), lb in self.rows.items() if sid == session_id]

    async def set(self, ctx, session_id, key, *, domain_code, name=None, note=None, keeper=None):  # type: ignore[no-untyped-def]
        if key == "img:taken":
            raise LabelConflict(key)
        self.calls.append({"key": key, "name": name, "note": note, "keeper": keeper})
        cur = self.rows.get((session_id, key), Label(key, "", "", False))
        cur = replace(
            cur,
            name=cur.name if name is None else name,
            note=cur.note if note is None else note,
            keeper=cur.keeper if keeper is None else keeper,
        )
        if not (cur.name or cur.note or cur.keeper):
            self.rows.pop((session_id, key), None)
            return None
        self.rows[(session_id, key)] = cur
        return cur


@pytest.fixture
def labels(client: TestClient) -> FakeLabelRepo:  # noqa: F811
    fake = FakeLabelRepo()
    client.app.state.artifact_labels = fake  # type: ignore[attr-defined]
    return fake


def test_label_routes_require_the_owner(client: TestClient, labels: FakeLabelRepo) -> None:  # noqa: F811
    assert client.get("/api/sessions/s1/artifact-labels").status_code == 401
    put = client.put("/api/sessions/s1/artifact-labels", json={"key": "img:a", "name": "x"})
    assert put.status_code == 401
    assert labels.calls == []


def test_owner_names_stars_and_clears_a_label(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    labels: FakeLabelRepo,
) -> None:
    login(client, repo)
    assert client.get("/api/sessions/s1/artifact-labels").json() == []

    resp = client.put(
        "/api/sessions/s1/artifact-labels", json={"key": "img:a", "name": "hero", "keeper": True}
    )
    assert resp.status_code == 200
    assert resp.json() == {"key": "img:a", "name": "hero", "note": "", "keeper": True}
    # Only the fields sent change.
    resp = client.put("/api/sessions/s1/artifact-labels", json={"key": "img:a", "note": "why"})
    assert resp.json() == {"key": "img:a", "name": "hero", "note": "why", "keeper": True}
    assert labels.calls[-1] == {"key": "img:a", "name": None, "note": "why", "keeper": None}
    assert client.get("/api/sessions/s1/artifact-labels").json() == [
        {"key": "img:a", "name": "hero", "note": "why", "keeper": True}
    ]

    cleared = client.put(
        "/api/sessions/s1/artifact-labels",
        json={"key": "img:a", "name": "", "note": "", "keeper": False},
    )
    assert cleared.json() == {"key": "img:a", "name": "", "note": "", "keeper": False}
    assert client.get("/api/sessions/s1/artifact-labels").json() == []


def test_label_routes_404_a_chat_the_owner_cannot_see(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    labels: FakeLabelRepo,
) -> None:
    login(client, repo)
    assert client.get("/api/sessions/ghost/artifact-labels").status_code == 404
    put = client.put("/api/sessions/ghost/artifact-labels", json={"key": "img:a", "name": "x"})
    assert put.status_code == 404
    taken = client.put("/api/sessions/s1/artifact-labels", json={"key": "img:taken", "name": "x"})
    assert taken.status_code == 409
    bad = client.put("/api/sessions/s1/artifact-labels", json={"key": "", "name": "x"})
    assert bad.status_code == 422
    assert labels.calls == []


async def test_the_turn_block_names_the_chats_labels(
    client: TestClient,  # noqa: F811
    labels: FakeLabelRepo,
    transcript: FakeTranscript,  # noqa: F811
    sessions_store: FakeAgentSessions,  # noqa: F811
) -> None:
    from jbrain.api import agent as agent_api

    owner = SessionContext(principal_id="p1", principal_kind="owner")
    info = await sessions_store.create(owner, domain_scopes=[], agent="jerv")
    request: Any = type("R", (), {"app": client.app})()
    # No labels: nothing is added to the turn.
    assert await agent_api._artifact_label_blocks(request, owner, info) == []

    labels.rows[(info.id, "img:abc")] = Label("img:abc", "hero", "", True)
    transcript.turns[info.id] = [
        TurnRecord(
            role="assistant",
            content="",
            tools=[
                {"view": {"view": "generated_image", "data": {"image_id": "abc", "prompt": "fox"}}}
            ],
        )
    ]
    blocks = await agent_api._artifact_label_blocks(request, owner, info)
    assert len(blocks) == 1 and isinstance(blocks[0], UserMessage)
    assert '- img:abc · image ★ keeper named "hero" (fox)' in blocks[0].text

    hidden = replace(info, id="ghost")
    assert await agent_api._artifact_label_blocks(request, owner, hidden) == []
