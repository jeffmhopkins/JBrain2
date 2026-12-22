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

    async def set(  # type: ignore[no-untyped-def]
        self,
        ctx,
        session_id,
        key,
        *,
        domain_code,
        name=None,
        note=None,
        role=None,
        source_for=None,
        kept=None,
    ):
        if key == "img:taken":
            raise LabelConflict(key)
        self.calls.append(
            {"key": key, "name": name, "note": note, "role": role, "source_for": source_for}
        )
        cur = self.rows.get((session_id, key), Label(key, "", ""))
        cur = replace(
            cur,
            name=cur.name if name is None else name,
            note=cur.note if note is None else note,
            role=("source" if source_for else cur.role) if role is None else role,
            source_for=cur.source_for if source_for is None else source_for,
            kept=cur.kept if kept is None else kept,
        )
        if not (cur.name or cur.note or cur.role or cur.kept):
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


def _out(  # type: ignore[no-untyped-def]
    key: str, name: str = "", note: str = "", role: str = "", source_for: str = "", kept=False
):
    return {
        "key": key,
        "name": name,
        "note": note,
        "role": role,
        "source_for": source_for,
        "kept": kept,
    }


def test_owner_names_marks_and_clears_a_label(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    labels: FakeLabelRepo,
) -> None:
    login(client, repo)
    assert client.get("/api/sessions/s1/artifact-labels").json() == []

    resp = client.put(
        "/api/sessions/s1/artifact-labels", json={"key": "img:a", "name": "hero", "role": "final"}
    )
    assert resp.status_code == 200
    assert resp.json() == _out("img:a", "hero", role="final")
    # Only the fields sent change.
    resp = client.put("/api/sessions/s1/artifact-labels", json={"key": "img:a", "note": "why"})
    assert resp.json() == _out("img:a", "hero", "why", "final")
    assert labels.calls[-1] == {
        "key": "img:a",
        "name": None,
        "note": "why",
        "role": None,
        "source_for": None,
    }
    # A source names the final it fed.
    src = client.put(
        "/api/sessions/s1/artifact-labels",
        json={"key": "music:m", "role": "source", "source_for": "img:a"},
    )
    assert src.json() == _out("music:m", role="source", source_for="img:a")
    assert client.get("/api/sessions/s1/artifact-labels").json() == [
        _out("img:a", "hero", "why", "final"),
        _out("music:m", role="source", source_for="img:a"),
    ]

    cleared = client.put(
        "/api/sessions/s1/artifact-labels",
        json={"key": "img:a", "name": "", "note": "", "role": ""},
    )
    assert cleared.json() == _out("img:a")
    assert [r["key"] for r in client.get("/api/sessions/s1/artifact-labels").json()] == ["music:m"]


def test_a_role_the_box_does_not_know_is_refused(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    labels: FakeLabelRepo,
) -> None:
    login(client, repo)
    for body in (
        {"key": "img:a", "role": "keeper"},
        {"key": "img:a", "keeper": True, "role": "draft"},
        {"key": "img:a", "source_for": "x" * 401},
        {"key": "img:a", "role": "final", "source_for": "img:b"},
        {"key": "img:a", "source_for": "img:a"},
    ):
        assert client.put("/api/sessions/s1/artifact-labels", json=body).status_code == 422
    assert labels.calls == []
    # A PWA cached from before Final and Source still stars a final.
    old = client.put("/api/sessions/s1/artifact-labels", json={"key": "img:a", "keeper": True})
    assert old.json()["role"] == "final"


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

    labels.rows[(info.id, "img:abc")] = Label("img:abc", "hero", "", "final")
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
    assert '- img:abc · image ★ final named "hero" (fox)' in blocks[0].text

    # A label on something a builder of the chat made reads with its title and maker.
    from jbrain.agent.session import AgentSessionInfo
    from tests.unit.test_agent_api import NOW

    sessions_store.add(
        AgentSessionInfo(
            "kid", "Page", "active", (), (), NOW, NOW, agent="builder", parent_session_id=info.id
        )
    )
    transcript.turns["kid"] = [
        TurnRecord(
            role="assistant",
            content="",
            tools=[
                {
                    "view": {
                        "view": "generated_image",
                        "data": {"image_id": "pg", "prompt": "a heron"},
                    }
                }
            ],
        )
    ]
    labels.rows[(info.id, "img:pg")] = Label("img:pg", "poster", "", "final")
    crew_block = (await agent_api._artifact_label_blocks(request, owner, info))[0]
    assert isinstance(crew_block, UserMessage)
    assert "img:pg" in crew_block.text and "made by Page, of your crew" in crew_block.text

    hidden = replace(info, id="ghost")
    assert await agent_api._artifact_label_blocks(request, owner, hidden) == []


def test_the_crew_route_folds_in_this_chats_children_only(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    sessions_store: FakeAgentSessions,  # noqa: F811
    transcript: FakeTranscript,  # noqa: F811
    labels: FakeLabelRepo,
) -> None:
    from jbrain.agent.session import AgentSessionInfo
    from tests.unit.test_agent_api import NOW

    def _child(sid: str, parent: str) -> AgentSessionInfo:
        return AgentSessionInfo(
            sid,
            f"{sid} title",
            "active",
            (),
            (),
            NOW,
            NOW,
            agent="builder",
            parent_session_id=parent,
        )

    sessions_store.add(_child("b1", "s1"))
    sessions_store.add(_child("x1", "other"))
    transcript.turns["b1"] = [TurnRecord(role="assistant", content="made a page")]
    assert client.get("/api/sessions/s1/crew").status_code == 401
    login(client, repo)
    got = client.get("/api/sessions/s1/crew").json()
    assert [(m["session_id"], m["title"], m["agent"]) for m in got] == [
        ("b1", "b1 title", "builder")
    ]
    assert got[0]["turns"][0]["content"] == "made a page"
    assert client.get("/api/sessions/ghost/crew").status_code == 404


def test_keep_is_a_tag_of_its_own_and_a_narration_cant_take_it(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    labels: FakeLabelRepo,
) -> None:
    login(client, repo)
    put = client.put("/api/sessions/s1/artifact-labels", json={"key": "img:a", "kept": True})
    assert put.json() == _out("img:a", kept=True)
    # Final beside it, and Keep off again, leave each other alone.
    put = client.put("/api/sessions/s1/artifact-labels", json={"key": "img:a", "role": "final"})
    assert put.json() == _out("img:a", role="final", kept=True)
    put = client.put("/api/sessions/s1/artifact-labels", json={"key": "img:a", "kept": False})
    assert put.json() == _out("img:a", role="final")
    narr = client.put("/api/sessions/s1/artifact-labels", json={"key": "narr:m", "kept": True})
    assert narr.status_code == 422
