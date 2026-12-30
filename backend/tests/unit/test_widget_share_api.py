"""The widget share: the owner's mint/list/revoke and the PUBLIC read and redraw.

No DB here: the link store and the library are faked (the RLS that pins a link to its one item
is `tests/integration/test_widget_share_pg.py`). Pinned: an unknown token is a 404, only the page
read counts as a view, the item is read under the link's pinned share context, a redraw runs at
most once every two minutes per item (failed runs included) under the minting owner narrowed to
`general`, the visitor never sees a run's error, a firewalled item can't be shared, and every
response is hardened and rate-limited.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jbrain.agent import widget_shares
from jbrain.agent.widgetlibrary import LibraryItem
from jbrain.agent.widgets import WidgetBusy
from jbrain.api import widget_library, widget_share
from jbrain.api.deps import current_principal, owner_only
from jbrain.db.session import SessionContext
from jbrain.locations.ratelimit import TokenBucket

NOW = datetime(2026, 12, 29, 22, 0, tzinfo=UTC)
ITEM_ID = "6f1c2c1e-0000-4000-8000-000000000001"
OWNER_ID = "6f1c2c1e-0000-4000-8000-0000000000aa"
ITEM = LibraryItem(
    id=ITEM_ID,
    domain_code="general",
    name="hp-countdown",
    title="Harry Potter: Episode Countdown",
    description="A countdown to the next episode.",
    topic="tv",
    code="print(1)",
    sources=(),
    controls=(),
    width=720,
    theme="dark",
    alert_template=None,
    alert_hold=1,
    files=(),
    preview_sha256="ab" * 32,
    code_by_owner=True,
    source_session_id=None,
    source_widget_id=None,
    source_digest=None,
    created_at=NOW,
    updated_at=NOW,
    preview_at=NOW - timedelta(minutes=10),
)
LINK = widget_shares.ShareLink(
    id="link-1",
    item_id=ITEM_ID,
    principal_id=OWNER_ID,
    created_at=NOW,
    revoked_at=None,
    last_viewed_at=None,
    view_count=0,
)


class FakeRepo:
    def __init__(self, box: Box) -> None:
        self.box = box

    async def get(self, ctx: SessionContext, item_id: str) -> LibraryItem | None:
        self.box.reads.append((ctx, item_id))
        return self.box.item


class Box:
    """The faked library: what was read under which context, and the refreshes it ran."""

    def __init__(self) -> None:
        self.item: LibraryItem | None = ITEM
        self.reads: list[tuple[SessionContext, str]] = []
        self.refreshes: list[SessionContext] = []
        self.refresh_error: str | None = None
        self.busy = False
        self.repo = FakeRepo(self)

    async def preview(self, ctx: SessionContext, item_id: str) -> bytes | None:
        self.reads.append((ctx, item_id))
        return b"\x89PNG" if self.item and self.item.preview_sha256 else None

    async def refresh(
        self, ctx: SessionContext, item_id: str, runner: Any
    ) -> tuple[LibraryItem, str | None]:
        self.refreshes.append(ctx)
        if self.busy:
            raise WidgetBusy("already refreshing")
        assert self.item is not None
        if self.refresh_error is None:
            self.item = replace(self.item, preview_at=datetime.now(UTC))
        return self.item, self.refresh_error


@pytest.fixture
def box(monkeypatch: pytest.MonkeyPatch) -> Box:
    widget_shares.forget_tries()
    box = Box()
    box.resolved: list[tuple[str, bool]] = []  # type: ignore[attr-defined]

    async def resolve(_m: Any, token: str, *, count_view: bool = False) -> Any:
        box.resolved.append((token, count_view))  # type: ignore[attr-defined]
        return LINK if token == "good" else None

    monkeypatch.setattr(widget_shares, "resolve_share", resolve)
    return box


def _app(box: Box, *, runner: object | None = object(), redraws: int = 50) -> TestClient:
    app = FastAPI()
    app.include_router(widget_share.router, prefix="/api")
    app.state.session_maker = object()
    app.state.widget_library = box
    app.state.widget_runner = runner
    app.state.widget_share_rate_limiter = TokenBucket(capacity=50, refill_per_sec=0.0)
    app.state.widget_share_redraw_rate_limiter = TokenBucket(capacity=redraws, refill_per_sec=0.0)
    return TestClient(app)


def _pinned(ctx: SessionContext) -> bool:
    return ctx.auth_context == "widget_share" and ctx.principal_id == LINK.id


def test_the_page_shows_the_item_hardened_and_counts_one_view(box: Box) -> None:
    client = _app(box)
    res = client.get("/api/widget-share/good")
    assert res.status_code == 200
    body = res.json()
    assert body["title"] == ITEM.title
    assert body["has_picture"] is True
    # Nothing about how it is made reaches a visitor.
    assert set(body) == {"title", "description", "has_picture", "drawn_at", "width", "research"}
    assert res.headers["referrer-policy"] == "no-referrer"
    assert res.headers["x-robots-tag"] == "noindex, nofollow"
    assert res.headers["cache-control"] == "no-store"
    assert all(_pinned(ctx) for ctx, _ in box.reads)
    pic = client.get("/api/widget-share/good/picture")
    assert pic.status_code == 200 and pic.content == b"\x89PNG"
    assert pic.headers["referrer-policy"] == "no-referrer"
    assert box.resolved == [("good", True), ("good", False)]  # type: ignore[attr-defined]


def test_an_unknown_token_or_a_gone_item_is_a_404(box: Box) -> None:
    client = _app(box)
    for path in ("", "/picture"):
        assert client.get(f"/api/widget-share/nope{path}").status_code == 404
    assert client.post("/api/widget-share/nope/redraw").status_code == 404
    box.item = None
    assert client.get("/api/widget-share/good").status_code == 404
    assert client.get("/api/widget-share/good/picture").status_code == 404
    assert client.post("/api/widget-share/good/redraw").status_code == 404
    assert box.refreshes == []


def test_a_redraw_runs_once_per_floor_as_the_owner_narrowed_to_general(box: Box) -> None:
    client = _app(box)
    first = client.post("/api/widget-share/good/redraw")
    assert first.status_code == 200
    assert len(box.refreshes) == 1
    ctx = box.refreshes[0]
    assert ctx.principal_id == OWNER_ID
    assert ctx.owner_scoped is True and list(ctx.domain_scopes) == ["general"]
    # The new picture is fresh, so the next open doesn't run it again.
    assert client.post("/api/widget-share/good/redraw").status_code == 200
    assert len(box.refreshes) == 1


def test_a_failing_run_is_floored_too_and_its_error_stays_on_the_box(box: Box) -> None:
    box.refresh_error = "the code failed: secret.txt says hunter2"
    client = _app(box)
    res = client.post("/api/widget-share/good/redraw")
    assert res.status_code == 200
    assert "hunter2" not in res.text and "failed" not in res.text
    client.post("/api/widget-share/good/redraw")
    assert len(box.refreshes) == 1


def test_a_run_already_going_or_no_sandbox_answers_with_the_picture_as_is(box: Box) -> None:
    box.busy = True
    assert _app(box).post("/api/widget-share/good/redraw").status_code == 200
    widget_shares.forget_tries()
    box.busy = False
    box.refreshes.clear()
    assert _app(box, runner=None).post("/api/widget-share/good/redraw").status_code == 200
    assert box.refreshes == []


def test_a_fresh_picture_is_not_redrawn(box: Box) -> None:
    box.item = replace(ITEM, preview_at=datetime.now(UTC) - timedelta(seconds=30))
    assert _app(box).post("/api/widget-share/good/redraw").status_code == 200
    assert box.refreshes == []


def test_the_redraw_is_rate_limited_per_visitor(box: Box) -> None:
    client = _app(box, redraws=1)
    assert client.post("/api/widget-share/good/redraw").status_code == 200
    assert client.post("/api/widget-share/good/redraw").status_code == 429


def test_the_redraw_takes_no_inputs(box: Box) -> None:
    # A body is ignored: nothing a visitor sends reaches the run.
    res = _app(box).post("/api/widget-share/good/redraw", json={"inputs": {"zoom": 9}})
    assert res.status_code == 200
    assert len(box.refreshes) == 1


# --- the owner's side ------------------------------------------------------------------------


class Owner:
    id = OWNER_ID
    kind = "owner"


def _owner_app(box: Box, monkeypatch: pytest.MonkeyPatch, calls: list[Any]) -> TestClient:
    async def mint(_m: Any, ctx: SessionContext, item: LibraryItem) -> Any:
        if item.domain_code != "general":
            raise widget_shares.ShareRefused("It was saved from a health chat.")
        calls.append(("mint", item.id))
        return "secret", LINK

    async def listed(_m: Any, ctx: SessionContext, item_id: str | None = None) -> Any:
        calls.append(("list", item_id))
        return [LINK]

    async def revoke(_m: Any, ctx: SessionContext, share_id: str) -> bool:
        calls.append(("revoke", share_id))
        return share_id == "link-1"

    monkeypatch.setattr(widget_shares, "mint_share", mint)
    monkeypatch.setattr(widget_shares, "list_shares", listed)
    monkeypatch.setattr(widget_shares, "revoke_share", revoke)
    app = FastAPI()
    app.include_router(widget_library.router, prefix="/api")
    app.dependency_overrides[owner_only] = lambda: Owner()
    app.dependency_overrides[current_principal] = lambda: Owner()
    app.state.session_maker = object()
    app.state.widget_library = box
    return TestClient(app)


def test_the_owner_mints_lists_and_revokes(box: Box, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[Any] = []
    client = _owner_app(box, monkeypatch, calls)
    minted = client.post(f"/api/agent/widget-library/{ITEM_ID}/shares")
    assert minted.status_code == 201
    assert minted.json()["token"] == "secret"
    listed = client.get(f"/api/agent/widget-library/{ITEM_ID}/shares").json()
    assert [link["id"] for link in listed] == ["link-1"]
    assert "token" not in listed[0]
    assert client.delete("/api/agent/widget-library/shares/link-1").status_code == 204
    assert client.delete("/api/agent/widget-library/shares/nope").status_code == 404
    assert calls == [("mint", ITEM_ID), ("list", ITEM_ID), ("revoke", "link-1"), ("revoke", "nope")]


def test_a_firewalled_item_cannot_be_shared(box: Box, monkeypatch: pytest.MonkeyPatch) -> None:
    box.item = replace(ITEM, domain_code="health")
    client = _owner_app(box, monkeypatch, [])
    res = client.post(f"/api/agent/widget-library/{ITEM_ID}/shares")
    assert res.status_code == 422
    assert "health" in res.json()["detail"]


async def test_mint_refuses_a_firewalled_item_before_touching_the_database() -> None:
    with pytest.raises(widget_shares.ShareRefused, match="finance"):
        await widget_shares.mint_share(
            object(),  # type: ignore[arg-type]
            SessionContext(principal_id=OWNER_ID, principal_kind="owner"),
            replace(ITEM, domain_code="finance"),
        )


def test_a_box_without_the_library_answers_404(box: Box) -> None:
    client = _app(box)
    del client.app.state.widget_library  # type: ignore[attr-defined]
    assert client.get("/api/widget-share/good").status_code == 404


def test_an_item_removed_mid_redraw_is_a_404(box: Box, monkeypatch: pytest.MonkeyPatch) -> None:
    async def gone(ctx: SessionContext, item_id: str, runner: Any) -> Any:
        raise LookupError("no such library widget")

    monkeypatch.setattr(box, "refresh", gone)
    assert _app(box).post("/api/widget-share/good/redraw").status_code == 404
