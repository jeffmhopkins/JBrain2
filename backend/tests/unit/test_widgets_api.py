"""The widget approval card's routes (WIDGETS_PLAN.md §4.3), with the repo faked. Its SQL and RLS
are tests/integration/test_chat_widgets_pg.py; every non-owner cookie is refused route by route
in test_route_auth_matrix."""

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from jbrain.agent.widgets import Source, StaleProposal, Widget, sources_digest
from jbrain.db.session import SessionContext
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

SID = "6f1c1f9e-0000-4000-8000-000000000001"
WID = "6f1c1f9e-0000-4000-8000-0000000000aa"
FEED = "https://api.adsb.lol/v2/point/34.6/-120.6/30"
NOW = datetime(2026, 12, 26, 20, 0, tzinfo=UTC)
ASKED = Widget(
    id=WID,
    session_id=SID,
    name="airspace-sweep",
    sources=(Source("near.json", FEED),),
    code="print(1)",
    proposed_at=NOW,
)
DIGEST = sources_digest(ASKED.sources)


class FakeWidgets:
    def __init__(self) -> None:
        self.row: Widget | None = ASKED
        self.calls: list[tuple[str, Any]] = []

    async def chat(self, ctx: SessionContext, session_id: str):  # type: ignore[no-untyped-def]
        return (ctx, "general") if session_id == SID else None

    async def get(self, ctx: SessionContext, session_id: str, widget_id: str) -> Widget | None:
        return self.row if self.row is not None and widget_id == self.row.id else None

    def _check(self, widget_id: str, digest: str) -> Widget | None:
        row = self.row
        if row is None or widget_id != row.id or row.proposed_at is None:
            return None
        if sources_digest(row.asked_sources) != digest:
            raise StaleProposal("These addresses changed since this card. Answer the newer one.")
        return row

    async def approve(self, ctx, session_id, widget_id, *, digest, now):  # type: ignore[no-untyped-def]
        self.calls.append(("approve", digest))
        row = self._check(widget_id, digest)
        if row is None:
            return None
        self.row = replace(row, approved_at=now, proposed_at=None)
        return self.row

    async def decline(self, ctx, session_id, widget_id, *, digest):  # type: ignore[no-untyped-def]
        self.calls.append(("decline", digest))
        row = self._check(widget_id, digest)
        if row is None:
            return None
        if row.approved_at is None:
            self.row = None
            return "declined"
        self.row = replace(row, proposed_at=None, proposed_sources=None)
        return "kept"


@pytest.fixture
def widgets(client: TestClient) -> FakeWidgets:  # noqa: F811
    fake = FakeWidgets()
    client.app.state.widgets = fake  # type: ignore[attr-defined]
    return fake


def _base(widget: str = WID, chat: str = SID) -> str:
    return f"/api/sessions/{chat}/widgets/{widget}"


def test_the_widget_routes_require_the_owner(
    client: TestClient,  # noqa: F811
    widgets: FakeWidgets,
) -> None:
    assert client.get(_base()).status_code == 401
    assert client.post(f"{_base()}/approve", json={"digest": DIGEST}).status_code == 401
    assert client.post(f"{_base()}/decline", json={"digest": DIGEST}).status_code == 401
    assert widgets.calls == []


def test_allow_approves_exactly_the_addresses_the_card_showed(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    widgets: FakeWidgets,
) -> None:
    login(client, repo)
    card = client.get(_base()).json()
    assert card == {
        "id": WID,
        "name": "airspace-sweep",
        "approved": False,
        "waiting": True,
        "sources": [{"name": "near.json", "url": FEED}],
        "digest": DIGEST,
    }
    stale = client.post(f"{_base()}/approve", json={"digest": "0" * 64})
    assert stale.status_code == 409 and "changed since" in stale.json()["detail"]
    got = client.post(f"{_base()}/approve", json={"digest": card["digest"]})
    assert got.status_code == 200
    assert got.json()["approved"] is True and got.json()["waiting"] is False
    # Answered once: a second tap finds nothing waiting.
    assert client.post(f"{_base()}/approve", json={"digest": DIGEST}).status_code == 404
    assert client.post(f"{_base()}/decline", json={"digest": DIGEST}).status_code == 404


def test_dont_removes_a_new_widget_and_keeps_an_approved_one(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    widgets: FakeWidgets,
) -> None:
    login(client, repo)
    assert client.post(f"{_base()}/decline", json={"digest": "f" * 64}).status_code == 409
    got = client.post(f"{_base()}/decline", json={"digest": DIGEST})
    assert got.status_code == 200 and got.json() == {"state": "declined"}
    assert client.get(_base()).status_code == 404
    widgets.row = replace(ASKED, approved_at=NOW, proposed_sources=ASKED.sources)
    got = client.post(f"{_base()}/decline", json={"digest": DIGEST})
    assert got.json() == {"state": "kept"}


def test_a_bad_id_another_chat_or_a_short_digest_is_refused(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    widgets: FakeWidgets,
) -> None:
    login(client, repo)
    assert client.get(_base(widget="nope")).status_code == 404
    assert client.get(_base(chat="nope")).status_code == 404
    other = "6f1c1f9e-0000-4000-8000-000000000009"
    assert client.get(_base(chat=other)).status_code == 404
    assert client.post(f"{_base()}/approve", json={"digest": "abc"}).status_code == 422
    assert client.post(f"{_base()}/approve", json={}).status_code == 422
    assert widgets.calls == []
