"""The owner's shared pads routes. The repo is faked (its RLS and rules are
`test_shared_pads_pg`); these pin the routes' shapes, the owner gate and the refusals."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from jbrain.api import shared_pads as api
from jbrain.models.shared_pads import (
    OWNER,
    PadChat,
    PadText,
    PadVersion,
    SharedPad,
    SharedPadError,
    SharedPadNotFound,
    check_body,
    check_name,
    line_count,
)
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
NOW = datetime(2026, 12, 22, tzinfo=UTC)


class FakeRepo:
    def __init__(self) -> None:
        self.pads: dict[uuid.UUID, dict[str, Any]] = {}
        self.switches: dict[uuid.UUID, bool] = {CHAT: False}
        self.grants_: dict[uuid.UUID, dict[uuid.UUID, str]] = {CHAT: {}}
        self.contexts: list[Any] = []

    def _out(self, pid: uuid.UUID) -> SharedPad:
        p = self.pads[pid]
        body = p["versions"][-1][1]
        return SharedPad(
            id=pid,
            name=p["name"],
            version=len(p["versions"]),
            size=len(body),
            lines=line_count(body),
            top_lines=p["top"],
            updated_at=NOW,
            deleted_at=NOW if p["gone"] else None,
            task_id=None,
            last_writer=OWNER,
            last_kind=p["versions"][-1][0],
            chats=sum(pid in g for g in self.grants_.values()),
        )

    async def list(self, db: Any, *, deleted: bool = False, tasks: bool = False) -> list:
        return [self._out(k) for k, p in self.pads.items() if p["gone"] == deleted and not tasks]

    async def purge_deleted(self, db: Any) -> int:
        return 0

    async def get(self, db: Any, pid: uuid.UUID) -> SharedPad | None:
        return self._out(pid) if pid in self.pads else None

    async def body(self, db: Any, pid: uuid.UUID, version: int | None = None) -> str | None:
        if pid not in self.pads:
            return None
        versions = self.pads[pid]["versions"]
        if version is None:
            return versions[-1][1]
        return versions[version - 1][1] if 0 < version <= len(versions) else None

    async def text(self, db: Any, pid: uuid.UUID, version: int | None = None) -> PadText | None:
        body = await self.body(db, pid, version)
        if body is None:
            return None
        at = version or len(self.pads[pid]["versions"])
        return PadText(at, body, list(self.pads[pid].get("marks", {}).get(at, [])))

    async def clear_mark(
        self, db: Any, pid: uuid.UUID, line: int, *, expect: int | None = None
    ) -> int:
        now = await self.text(db, pid)
        assert now is not None
        kept = [m for m in now.marks if not m["from"] <= line <= m["to"]]
        if len(kept) == len(now.marks):
            raise SharedPadError(f"Line {line} is not in a marked block.")
        version = await self.write(
            db, pid, now.body, writer=OWNER, kind="clear_mark", expect=expect
        )
        self.pads[pid].setdefault("marks", {})[version] = kept
        return version

    async def create(self, db: Any, name: str, body: str, *, writer: str) -> uuid.UUID:
        name = check_name(name)
        check_body(body)
        if any(p["name"].lower() == name.lower() for p in self.pads.values()):
            raise SharedPadError("A pad with that name already exists.")
        pid = uuid.uuid4()
        self.pads[pid] = {"name": name, "top": 0, "gone": False, "versions": [("create", body)]}
        return pid

    async def write(
        self,
        db: Any,
        pid: uuid.UUID,
        body: str,
        *,
        writer: str,
        kind: str = "edit",
        expect: int | None = None,
        note: str = "",
    ) -> int:
        if pid not in self.pads:
            raise SharedPadNotFound("No such pad.")
        versions = self.pads[pid]["versions"]
        if expect is not None and expect != len(versions):
            raise SharedPadError(f"The pad changed since version {expect}.")
        versions.append((kind, body))
        return len(versions)

    async def change(self, db: Any, pid: uuid.UUID, *, writer: str, **what: Any) -> int:
        if pid not in self.pads:
            raise SharedPadNotFound("No such pad.")
        p = self.pads[pid]
        if what.get("name") is not None:
            p["name"] = check_name(what["name"])
        if what.get("top_lines") is not None:
            p["top"] = what["top_lines"]
        if what.get("deleted") is not None:
            p["gone"] = what["deleted"]
        p["versions"].append(("change", p["versions"][-1][1]))
        return len(p["versions"])

    async def restore(self, db: Any, pid: uuid.UUID, version: int, *, writer: str) -> int:
        old = await self.body(db, pid, version)
        if old is None:
            raise SharedPadNotFound("No such version.")
        return await self.write(db, pid, old, writer=writer, kind="restore")

    async def undo(self, db: Any, pid: uuid.UUID, version: int, *, writer: str) -> int:
        before = await self.body(db, pid, version - 1)
        if before is None:
            raise SharedPadNotFound(f"Version {version} or the one before it is no longer kept.")
        return await self.write(db, pid, before, writer=writer, kind="undo")

    async def writer_titles(self, db: Any, writers: list[str]) -> dict[str, str]:
        return {str(CHAT): "Roof repair quotes"} if str(CHAT) in writers else {}

    async def history(self, db: Any, pid: uuid.UUID) -> list[PadVersion]:
        versions = self.pads.get(pid, {"versions": []})["versions"]
        return [
            PadVersion(n, str(CHAT) if kind == "edit" else OWNER, kind, "", len(body), NOW)
            for n, (kind, body) in reversed(list(enumerate(versions, 1)))
        ]

    async def chats(self, db: Any, pid: uuid.UUID) -> list[PadChat]:
        return [
            PadChat(c, "Roof repair quotes", g[pid], self.switches[c])  # type: ignore[arg-type]
            for c, g in self.grants_.items()
            if pid in g
        ]

    async def switch(self, db: Any, chat: uuid.UUID) -> bool | None:
        return self.switches.get(chat)

    async def set_switch(self, db: Any, chat: uuid.UUID, on: bool) -> None:
        if on and chat != CHAT:
            raise SharedPadError("This chat may not use shared pads.")
        self.switches[chat] = on

    async def grants(self, db: Any, chat: uuid.UUID) -> dict:
        return dict(self.grants_.get(chat, {}))

    async def set_grant(self, db: Any, chat: uuid.UUID, pid: uuid.UUID, mode: str | None) -> None:
        if mode is None:
            self.grants_[chat].pop(pid, None)
        else:
            self.grants_[chat][pid] = mode


@pytest.fixture
def pads(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> FakeRepo:  # noqa: F811
    fake = FakeRepo()

    @asynccontextmanager
    async def _db(_maker: object, ctx: Any):  # type: ignore[no-untyped-def]
        fake.contexts.append(ctx)
        yield None

    monkeypatch.setattr(api, "SharedPadRepo", lambda: fake)
    monkeypatch.setattr(api, "scoped_session", _db)
    client.app.state.session_maker = object()  # type: ignore[attr-defined]
    return fake


def test_the_routes_require_the_owner(client: TestClient, pads: FakeRepo) -> None:  # noqa: F811
    assert client.get("/api/shared-pads").status_code == 401
    assert client.post("/api/shared-pads", json={"name": "x"}).status_code == 401
    assert client.get(f"/api/sessions/{CHAT}/shared-pads").status_code == 401
    assert client.put(f"/api/sessions/{CHAT}/shared-pads", json={"on": True}).status_code == 401
    assert pads.pads == {} and pads.switches[CHAT] is False


def test_owner_makes_edits_restores_renames_and_deletes_a_pad(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    pads: FakeRepo,
) -> None:
    login(client, repo)
    made = client.post("/api/shared-pads", json={"name": "House projects", "body": "roof\n"})
    assert made.status_code == 201
    pid = made.json()["id"]
    assert made.json()["lines"] == 1
    # Every route runs as the owner's own pad context, the one that reaches every pad.
    assert {c.agent_role for c in pads.contexts} == {"owner"}
    dup = client.post("/api/shared-pads", json={"name": "house projects"})
    assert dup.status_code == 409 and "already exists" in dup.json()["detail"]
    bad = client.post("/api/shared-pads", json={"name": "-x"})
    assert bad.status_code == 409
    wrote = client.put(
        f"/api/shared-pads/{pid}", json={"body": "roof\ngutters\n", "base_version": 1}
    )
    assert wrote.json()["version"] == 2
    stale = client.put(f"/api/shared-pads/{pid}", json={"body": "x", "base_version": 1})
    assert stale.status_code == 409
    now = client.get(f"/api/shared-pads/{pid}").json()
    assert (now["version"], now["content"]) == (2, "roof\ngutters\n")
    diff = client.get(f"/api/shared-pads/{pid}", params={"diff": 1}).json()
    assert diff["diff_from"] == 1 and "+gutters" in diff["content"]
    assert client.get(f"/api/shared-pads/{pid}", params={"version": 9}).status_code == 404
    assert client.get(f"/api/shared-pads/{pid}", params={"diff": 9}).status_code == 404
    assert client.get(f"/api/shared-pads/{uuid.uuid4()}").status_code == 404
    assert client.get("/api/shared-pads/not-a-uuid").status_code == 404
    restored = client.post(f"/api/shared-pads/{pid}/restore", json={"version": 1})
    assert restored.json()["version"] == 3
    assert client.post(f"/api/shared-pads/{pid}/restore", json={"version": 99}).status_code == 404
    versions = client.get(f"/api/shared-pads/{pid}/versions").json()
    assert [v["version"] for v in versions] == [3, 2, 1]
    assert client.get(f"/api/shared-pads/{uuid.uuid4()}/versions").status_code == 404
    renamed = client.patch(f"/api/shared-pads/{pid}", json={"name": "Home", "top_lines": 3})
    assert (renamed.json()["name"], renamed.json()["top_lines"]) == ("Home", 3)
    assert client.patch(f"/api/shared-pads/{pid}", json={"top_lines": 41}).status_code == 422
    assert client.patch(f"/api/shared-pads/{pid}", json={"name": "-x"}).status_code == 409
    assert client.patch(f"/api/shared-pads/{uuid.uuid4()}", json={"name": "X"}).status_code == 404
    unknown = client.put(f"/api/shared-pads/{uuid.uuid4()}", json={"body": "x", "base_version": 1})
    assert unknown.status_code == 404
    assert client.get(f"/api/shared-pads/{uuid.uuid4()}/chats").status_code == 404
    gone = client.delete(f"/api/shared-pads/{pid}")
    assert gone.json()["deleted_at"] is not None
    assert client.get("/api/shared-pads").json() == []
    assert [p["id"] for p in client.get("/api/shared-pads?deleted=true").json()] == [pid]
    assert client.post(f"/api/shared-pads/{pid}/undelete").json()["deleted_at"] is None
    assert client.delete(f"/api/shared-pads/{uuid.uuid4()}").status_code == 404


def test_a_chats_switch_and_its_pad_modes(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    pads: FakeRepo,
) -> None:
    login(client, repo)
    pid = client.post("/api/shared-pads", json={"name": "Gift ideas"}).json()["id"]
    start = client.get(f"/api/sessions/{CHAT}/shared-pads").json()
    assert start == {
        "on": False,
        "pads": [
            {
                "id": pid,
                "name": "Gift ideas",
                "size": 0,
                "top_lines": 0,
                "mode": "off",
                "top_chars": 0,
            }
        ],
    }
    turned = client.put(f"/api/sessions/{CHAT}/shared-pads", json={"on": True}).json()
    assert turned["on"] and turned["pads"][0]["mode"] == "edit"
    other = uuid.uuid4()
    pads.switches[other] = False
    refused = client.put(f"/api/sessions/{other}/shared-pads", json={"on": True})
    assert refused.status_code == 409 and "may not use" in refused.json()["detail"]
    assert (
        client.put(f"/api/sessions/{uuid.uuid4()}/shared-pads", json={"on": True}).status_code
        == 404
    )
    assert client.get(f"/api/sessions/{uuid.uuid4()}/shared-pads").status_code == 404
    edit = client.put(f"/api/sessions/{CHAT}/shared-pads/{pid}", json={"mode": "edit"}).json()
    assert edit["pads"][0]["mode"] == "edit"
    (chat,) = client.get(f"/api/shared-pads/{pid}/chats").json()
    assert (chat["id"], chat["mode"], chat["on"]) == (str(CHAT), "edit", True)
    off = client.put(f"/api/sessions/{CHAT}/shared-pads/{pid}", json={"mode": "off"}).json()
    assert off["pads"][0]["mode"] == "off"
    missing = client.put(f"/api/sessions/{CHAT}/shared-pads/{uuid.uuid4()}", json={"mode": "read"})
    assert missing.status_code == 404


def test_turning_pads_on_gives_every_pad_edit_but_keeps_a_picked_mode(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    pads: FakeRepo,
) -> None:
    login(client, repo)
    gifts = client.post("/api/shared-pads", json={"name": "Gift ideas"}).json()["id"]
    meals = client.post("/api/shared-pads", json={"name": "Meal plan"}).json()["id"]
    client.put(f"/api/sessions/{CHAT}/shared-pads/{gifts}", json={"mode": "read"})
    on = client.put(f"/api/sessions/{CHAT}/shared-pads", json={"on": True}).json()
    assert {p["id"]: p["mode"] for p in on["pads"]} == {gifts: "read", meals: "edit"}
    # Already on: the switch leaves an Off the owner picked since alone.
    client.put(f"/api/sessions/{CHAT}/shared-pads/{meals}", json={"mode": "off"})
    again = client.put(f"/api/sessions/{CHAT}/shared-pads", json={"on": True}).json()
    assert {p["id"]: p["mode"] for p in again["pads"]} == {gifts: "read", meals: "off"}
    # Off turns nothing on.
    client.put(f"/api/sessions/{CHAT}/shared-pads", json={"on": False})
    assert pads.grants_[CHAT] == {uuid.UUID(gifts): "read"}


def test_the_rules_the_repo_checks_before_the_database() -> None:
    assert check_name("  House   projects ") == "House projects"
    assert check_name("A") == "A"
    for bad in ("", "-a", "a" * 49, "a:b", "trailing-"):
        with pytest.raises(SharedPadError):
            check_name(bad)
    check_body("x" * 64_000)
    with pytest.raises(SharedPadError, match="64 KB"):
        check_body("x" * 64_001)
    assert (line_count(""), line_count("a"), line_count("a\n"), line_count("a\nb")) == (0, 1, 1, 2)


def test_a_read_carries_its_marks_and_the_owner_clears_one(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    pads: FakeRepo,
) -> None:
    login(client, repo)
    made = client.post("/api/shared-pads", json={"name": "Trip", "body": "a\nb\nc\n"}).json()
    pid = uuid.UUID(made["id"])
    pads.pads[pid]["marks"] = {1: [{"from": 2, "to": 3, "at": "2026-12-22"}]}
    read = client.get(f"/api/shared-pads/{pid}").json()
    assert read["marks"] == [{"from": 2, "to": 3, "at": "2026-12-22"}]
    missed = client.post(f"/api/shared-pads/{pid}/clear-mark", json={"line": 1, "base_version": 1})
    assert missed.status_code == 409
    stale = client.post(f"/api/shared-pads/{pid}/clear-mark", json={"line": 2, "base_version": 9})
    assert stale.status_code == 409
    cleared = client.post(f"/api/shared-pads/{pid}/clear-mark", json={"line": 3, "base_version": 1})
    assert cleared.status_code == 200 and cleared.json()["version"] == 2
    assert client.get(f"/api/shared-pads/{pid}").json()["marks"] == []
    nope = client.post("/api/shared-pads/nope/clear-mark", json={"line": 1, "base_version": 1})
    assert nope.status_code in (404, 422)


def test_a_receipts_undo_takes_back_one_version_and_history_names_the_chat(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    pads: FakeRepo,
) -> None:
    login(client, repo)
    pid = client.post("/api/shared-pads", json={"name": "House", "body": "a\n"}).json()["id"]
    client.put(f"/api/shared-pads/{pid}", json={"body": "a\nb\n", "base_version": 1})
    undone = client.post(f"/api/shared-pads/{pid}/undo", json={"version": 2})
    assert undone.status_code == 200 and undone.json()["version"] == 3
    assert client.get(f"/api/shared-pads/{pid}").json()["content"] == "a\n"
    kept = client.get(f"/api/shared-pads/{pid}/versions").json()
    assert [v["writer_title"] for v in kept] == ["", "Roof repair quotes", ""]
    assert client.post(f"/api/shared-pads/{pid}/undo", json={"version": 9}).status_code == 404
    assert client.post(f"/api/shared-pads/{pid}/undo", json={"version": 1}).status_code == 422


def test_a_chats_section_counts_only_the_tops_it_loads(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    pads: FakeRepo,
) -> None:
    login(client, repo)
    pid = client.post("/api/shared-pads", json={"name": "House", "body": "one\ntwo\n"}).json()["id"]
    client.patch(f"/api/shared-pads/{pid}", json={"top_lines": 1})
    off = client.get(f"/api/sessions/{CHAT}/shared-pads").json()["pads"][0]
    assert off["top_chars"] == 0
    client.put(f"/api/sessions/{CHAT}/shared-pads/{pid}", json={"mode": "read"})
    assert client.get(f"/api/sessions/{CHAT}/shared-pads").json()["pads"][0]["top_chars"] == len(
        "one"
    )
