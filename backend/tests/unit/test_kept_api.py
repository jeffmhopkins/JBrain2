"""The Kept shelf's routes and the Delete route's save-first rule, with the repo faked (its RLS
is `test_kept_artifacts_rls`)."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jbrain.agent.kept_artifacts import Kept, can_keep
from jbrain.agent.session import AgentSessionInfo
from jbrain.storage import FsBlobStore, FsDerivedStore
from tests.unit.test_agent_api import (  # noqa: F401
    NOW,
    FakeAgentSessions,
    FakeAuthRepo,
    chat_attachments,
    chat_blobs,
    client,
    login,
    repo,
    runlog,
    sessions_store,
    transcript,
)


def _kept(kid: str, sha: str | None = None) -> Kept:
    return Kept(
        id=kid,
        key=f"doc:{kid}",
        kind="document",
        title="Go-bag list",
        name="",
        note="",
        role="final",
        chat_title="Storm prep",
        view={"view": "markdown_document", "data": {"title": "Go-bag list", "markdown": "x"}},
        filename="list.txt" if sha else "",
        media_type="text/plain" if sha else "",
        size_bytes=3 if sha else 0,
        kept_at=datetime(2026, 12, 22, tzinfo=UTC),
        sha256=sha,
    )


class FakeKept:
    def __init__(self, sessions: FakeAgentSessions, *, broken: bool = False) -> None:
        self.rows: dict[str, Kept] = {}
        self.sessions = sessions
        self.broken = broken
        # Whether the chat was still there when its kept artifacts were saved.
        self.saved_while_there: list[bool] = []

    async def save_from_chat(self, ctx, session_id):  # type: ignore[no-untyped-def]
        self.saved_while_there.append(session_id in self.sessions._by_id)
        if self.broken:
            raise RuntimeError("disk full")
        return []

    async def list(self, ctx):  # type: ignore[no-untyped-def]
        return list(self.rows.values())

    async def get(self, ctx, kept_id):  # type: ignore[no-untyped-def]
        if kept_id == "bad":
            raise ValueError("not a uuid")
        return self.rows.get(kept_id)

    async def remove(self, ctx, ids):  # type: ignore[no-untyped-def]
        for i in ids:
            self.rows.pop(i, None)


@pytest.fixture
def kept(client: TestClient, sessions_store: FakeAgentSessions) -> FakeKept:  # noqa: F811
    fake = FakeKept(sessions_store)
    client.app.state.kept_artifacts = fake  # type: ignore[attr-defined]
    return fake


def test_the_shelf_is_the_owners_alone(client: TestClient, kept: FakeKept) -> None:  # noqa: F811
    assert client.get("/api/kept").status_code == 401
    assert client.delete("/api/kept/k1").status_code == 401


def test_delete_saves_what_is_kept_before_the_chat_goes(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    sessions_store: FakeAgentSessions,  # noqa: F811
    kept: FakeKept,
) -> None:
    login(client, repo)
    sessions_store.add(AgentSessionInfo("sess-1", "", "active", ("general",), (), NOW, NOW))
    assert client.delete("/api/sessions/sess-1").status_code == 204
    assert kept.saved_while_there == [True]
    assert "sess-1" not in sessions_store._by_id


def test_a_save_that_fails_keeps_the_chat(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    sessions_store: FakeAgentSessions,  # noqa: F811
    kept: FakeKept,
) -> None:
    login(client, repo)
    kept.broken = True
    sessions_store.add(AgentSessionInfo("sess-1", "", "active", ("general",), (), NOW, NOW))
    with pytest.raises(RuntimeError):
        client.delete("/api/sessions/sess-1")
    assert "sess-1" in sessions_store._by_id


def test_the_shelf_lists_serves_and_removes(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    kept: FakeKept,
) -> None:
    login(client, repo)
    kept.rows = {"k1": _kept("k1"), "k2": _kept("k2", sha="ab" * 32)}
    out = client.get("/api/kept").json()
    assert [(k["id"], k["has_file"], k["chat_title"]) for k in out] == [
        ("k1", False, "Storm prep"),
        ("k2", True, "Storm prep"),
    ]
    assert "sha256" not in out[0]
    assert client.get("/api/kept/k1/file").status_code == 404
    assert client.get("/api/kept/bad/file").status_code == 404
    assert client.delete("/api/kept/nope").status_code == 404
    assert client.delete("/api/kept/k1").status_code == 204
    assert [k["id"] for k in client.get("/api/kept").json()] == ["k2"]


def test_a_narration_cant_be_kept_yet() -> None:
    assert not can_keep("narr:m") and not can_keep("plan:p") and not can_keep("crops:c")
    assert not can_keep("widget:w")
    assert can_keep("img:a") and can_keep("doc:Go-bag list")


def test_a_kept_file_is_kept_on_the_phone_for_good(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    kept: FakeKept,
    tmp_path: Path,
) -> None:
    login(client, repo)
    blobs = FsBlobStore(tmp_path)
    client.app.state.blob_store = blobs  # type: ignore[attr-defined]
    sha = asyncio.run(blobs.put(b"abc"))
    kept.rows = {"k1": _kept("k1", sha=sha)}
    got = client.get("/api/kept/k1/file")
    assert got.status_code == 200 and got.content == b"abc"
    assert got.headers["cache-control"] == "private, max-age=31536000, immutable"
    assert got.headers["x-content-type-options"] == "nosniff"
    assert "list.txt" in got.headers["content-disposition"]
    again = client.get("/api/kept/k1/file", headers={"If-None-Match": got.headers["etag"]})
    assert again.status_code == 304 and again.content == b""


def test_a_kept_photo_has_a_small_version(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    kept: FakeKept,
    tmp_path: Path,
) -> None:
    import io

    from PIL import Image

    login(client, repo)
    blobs = FsBlobStore(tmp_path)
    client.app.state.blob_store = blobs  # type: ignore[attr-defined]
    client.app.state.derived_store = FsDerivedStore(tmp_path / "derived")  # type: ignore[attr-defined]
    buf = io.BytesIO()
    Image.new("RGB", (1600, 900), (0, 0, 0)).save(buf, format="PNG")
    sha = asyncio.run(blobs.put(buf.getvalue()))
    kept.rows = {"k1": replace(_kept("k1", sha=sha), media_type="image/png"), "k2": _kept("k2")}
    got = client.get("/api/kept/k1/small/640")
    assert got.status_code == 200 and got.headers["content-type"] == "image/webp"
    assert client.get("/api/kept/k2/small/640").status_code == 404
