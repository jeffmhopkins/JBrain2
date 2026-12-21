"""The Artifacts panel's pad routes: list a chat's pad files, read one or a kept version, list
its versions and restore one. The repo is faked (its RLS is `test_chat_pad_pg`)."""

import asyncio
import uuid
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient

from jbrain.api import sessions as sessions_api
from jbrain.models.pad import OWNER_SCOPE
from tests.unit.pad_fakes import FakePad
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

CHAT = uuid.uuid4()


@asynccontextmanager
async def _no_db(*_args: object, **_kwargs: object):  # type: ignore[no-untyped-def]
    yield None


@pytest.fixture
def pad(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> FakePad:  # noqa: F811
    fake = FakePad()
    monkeypatch.setattr(sessions_api, "PadRepo", lambda: fake)
    monkeypatch.setattr(sessions_api, "scoped_session", _no_db)
    client.app.state.session_maker = object()  # type: ignore[attr-defined]
    asyncio.run(fake.put(None, CHAT, "video.html", "one\n", scope=OWNER_SCOPE))
    asyncio.run(fake.put(None, CHAT, "video.html", "two\n", scope=OWNER_SCOPE))
    return fake


def test_pad_routes_require_the_owner(client: TestClient, pad: FakePad) -> None:  # noqa: F811
    assert client.get(f"/api/sessions/{CHAT}/pad").status_code == 401
    assert client.get(f"/api/sessions/{CHAT}/pad/video.html").status_code == 401
    restore = client.post(f"/api/sessions/{CHAT}/pad/video.html/restore", json={"version": 1})
    assert restore.status_code == 401
    assert client.delete(f"/api/sessions/{CHAT}/pad/video.html").status_code == 401
    assert pad.files[CHAT]["video.html"] == "two\n"


def test_owner_lists_reads_and_restores_a_pad_file(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    pad: FakePad,
) -> None:
    login(client, repo)
    (listed,) = client.get(f"/api/sessions/{CHAT}/pad").json()
    assert (listed["name"], listed["lines"], listed["size"]) == ("video.html", 1, 4)
    now = client.get(f"/api/sessions/{CHAT}/pad/video.html").json()
    assert now == {"name": "video.html", "version": 2, "content": "two\n", "diff_from": None}
    old = client.get(f"/api/sessions/{CHAT}/pad/video.html", params={"version": 1}).json()
    assert old["content"] == "one\n"
    diff = client.get(f"/api/sessions/{CHAT}/pad/video.html", params={"diff": 1}).json()
    assert diff["diff_from"] == 1 and "-one\n+two" in diff["content"]
    missing = client.get(f"/api/sessions/{CHAT}/pad/video.html", params={"diff": 7})
    assert missing.status_code == 404
    versions = client.get(f"/api/sessions/{CHAT}/pad/video.html/versions").json()
    assert [v["version"] for v in versions] == [2, 1]
    restored = client.post(f"/api/sessions/{CHAT}/pad/video.html/restore", json={"version": 1})
    assert restored.status_code == 200 and restored.json()["version"] == 3
    assert restored.json()["note"] == ""
    newest = client.get(f"/api/sessions/{CHAT}/pad/video.html/versions").json()[0]
    assert newest["note"] == "restored v1"
    assert pad.files[CHAT]["video.html"] == "one\n"


def test_missing_things_are_404(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    pad: FakePad,
) -> None:
    login(client, repo)
    assert client.get("/api/sessions/not-a-uuid/pad").status_code == 404
    assert client.get(f"/api/sessions/{CHAT}/pad/nope.md").status_code == 404
    assert client.get(f"/api/sessions/{CHAT}/pad/nope.md/versions").status_code == 404
    v9 = client.get(f"/api/sessions/{CHAT}/pad/video.html", params={"version": 9})
    assert v9.status_code == 404
    gone = client.post(f"/api/sessions/{CHAT}/pad/video.html/restore", json={"version": 9})
    assert gone.status_code == 404
    assert client.get(f"/api/sessions/{uuid.uuid4()}/pad").json() == []


def test_owner_deletes_a_pad_file(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    pad: FakePad,
) -> None:
    login(client, repo)
    assert client.delete(f"/api/sessions/{CHAT}/pad/video.html").status_code == 204
    assert client.get(f"/api/sessions/{CHAT}/pad").json() == []
    assert client.delete(f"/api/sessions/{CHAT}/pad/video.html").status_code == 404


def test_a_huge_diff_is_cut(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sessions_api, "MAX_PAD_DIFF_CHARS", 100)
    out = sessions_api._pad_diff("f", "a\n" * 200, "b\n" * 200, 1, 2)
    assert len(out) < 200 and "more characters]" in out
