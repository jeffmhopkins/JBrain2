"""The widget approval card's routes (WIDGETS_PLAN.md §4.3) and the widget card's refresh and
controls (§5, §5b), with the repo and the runner faked. Its SQL and RLS
are tests/integration/test_chat_widgets_pg.py; every non-owner cookie is refused route by route
in test_route_auth_matrix."""

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from jbrain.agent.widgetcontrols import checked_values, inputs_of, parse_controls
from jbrain.agent.widgets import Result, Source, StaleProposal, Widget, WidgetBusy, WidgetRefused
from jbrain.agent.widgettools import WidgetRun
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
DIGEST = ASKED.digest


class FakeWidgets:
    def __init__(self) -> None:
        self.row: Widget | None = ASKED
        self.calls: list[tuple[str, Any]] = []

    async def chat(self, ctx: SessionContext, session_id: str):  # type: ignore[no-untyped-def]
        return (ctx, "general") if session_id == SID else None

    async def get(self, ctx: SessionContext, session_id: str, widget_id: str) -> Widget | None:
        return self.row if self.row is not None and widget_id == self.row.id else None

    async def locate(self, ctx: SessionContext, widget_id: str) -> str | None:
        return self.row.session_id if self.row is not None and widget_id == self.row.id else None

    async def set_values(self, ctx, session_id, widget_id, raw, *, now):  # type: ignore[no-untyped-def]
        self.calls.append(("values", raw))
        row = self.row
        if row is None or widget_id != row.id:
            return None
        try:
            values = checked_values(row.controls, raw)
        except ValueError as exc:
            raise WidgetRefused(str(exc)) from exc
        kept = {k: v for k, v in row.control_values.items() if k in inputs_of(row.controls)}
        self.row = replace(row, control_values=kept | values)
        return self.row

    def _check(self, widget_id: str, digest: str) -> Widget | None:
        row = self.row
        if row is None or widget_id != row.id or row.proposed_at is None:
            return None
        if row.digest != digest:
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


class FakeRunner:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.refuse: WidgetRefused | None = None

    async def run(self, ctx, scoped, widget, *, action=None):  # type: ignore[no-untyped-def]
        self.calls.append({"ctx": ctx, "widget": widget, "action": action})
        if self.refuse is not None:
            raise self.refuse
        if not widget.approved:
            raise WidgetRefused(f"{widget.name} waits for the owner's OK on its card.")
        return WidgetRun(
            result=Result("<b>x</b>", {"n": 1}, "2026-12-26T20:01:00Z", None),
            image_id="img-new",
            fetched_at="2026-12-26T20:01:30+00:00",
        )


@pytest.fixture
def widgets(client: TestClient) -> FakeWidgets:  # noqa: F811
    fake = FakeWidgets()
    client.app.state.widgets = fake  # type: ignore[attr-defined]
    return fake


@pytest.fixture
def runner(client: TestClient) -> FakeRunner:  # noqa: F811
    fake = FakeRunner()
    client.app.state.widget_runner = fake  # type: ignore[attr-defined]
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
        "controls": [],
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


# --- the widget card: refresh and controls ---------------------------------------------------

CONTROLS = parse_controls(
    [
        {"type": "number", "name": "radius", "label": "Radius", "min": 10, "max": 60, "step": 5},
        {"type": "choice", "name": "show", "label": "Show", "options": ["all", "low"]},
        {"type": "text", "name": "note", "label": "Note"},
        {"type": "button", "label": "Zoom in", "action": "zoom-in"},
        {"type": "ask", "label": "Ask Dave", "message": "What is inside {radius} nm?"},
    ]
)
LIVE = replace(
    ASKED,
    sources=(Source("near.json", "https://api.adsb.lol/v2/point/1/2/{radius}"),),
    controls=CONTROLS,
    approved_at=NOW,
    proposed_at=None,
    last_image_id="img-old",
    last_run_at=NOW,
    last_ok_at=NOW,
    last_result={"as_of": "2026-12-26T19:59:00Z", "fetched_at": "2026-12-26T20:00:00+00:00"},
)


def _card(widget: str = WID) -> str:
    return f"/api/agent/widgets/{widget}"


def test_the_card_routes_are_owner_only(
    client: TestClient,  # noqa: F811
    widgets: FakeWidgets,
    runner: FakeRunner,
) -> None:
    assert client.get(_card()).status_code == 401
    assert client.post(f"{_card()}/run", json={}).status_code == 401
    assert client.put(f"{_card()}/controls", json={"values": {}}).status_code == 401
    assert runner.calls == [] and widgets.calls == []


def test_the_card_reads_the_newest_state_with_the_filled_ask(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    widgets: FakeWidgets,
) -> None:
    login(client, repo)
    widgets.row = replace(LIVE, control_values={"radius": 40})
    got = client.get(_card()).json()
    assert got["image_id"] == "img-old" and got["as_of"] == "2026-12-26T19:59:00Z"
    assert got["fetched_at"] == "2026-12-26T20:00:00+00:00" and got["running"] is False
    assert got["values"] == {"radius": 40, "show": "all", "note": ""}
    assert got["ask"] == "What is inside 40 nm?"
    assert [c["type"] for c in got["controls"]] == ["number", "choice", "text", "button", "ask"]
    assert client.get(_card("nope")).status_code == 404
    assert client.get(_card("6f1c1f9e-0000-4000-8000-0000000000bb")).status_code == 404


def test_refresh_runs_the_widget_with_no_turn_and_returns_the_new_picture(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    widgets: FakeWidgets,
    runner: FakeRunner,
) -> None:
    login(client, repo)
    widgets.row = LIVE
    got = client.post(f"{_card()}/run", json={})
    assert got.status_code == 200
    body = got.json()
    assert body["image_id"] == "img-new" and body["as_of"] == "2026-12-26T20:01:00Z"
    assert body["fetched_at"] == "2026-12-26T20:01:30+00:00" and body["error"] is None
    # The stamps are the row's, as the run wrote them, not the route's own clock.
    assert body["ran_at"] == NOW.isoformat() and body["ok_at"] == NOW.isoformat()
    [call] = runner.calls
    assert call["action"] is None and call["widget"] == LIVE
    # The run reads the pad as the chat's root turn would, under the chat's narrowed scope.
    assert call["ctx"].agent_session_id == SID and "pad_read" in call["ctx"].agent_tools
    assert call["ctx"].depth == 0 and call["ctx"].helper is None
    # With no body at all, it is the refresh chip too.
    assert client.post(f"{_card()}/run").status_code == 200
    pressed = client.post(f"{_card()}/run", json={"action": "zoom-in"})
    assert pressed.status_code == 200 and runner.calls[-1]["action"] == "zoom-in"


def test_a_failed_run_still_answers_with_the_last_picture_and_its_error(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    widgets: FakeWidgets,
    runner: FakeRunner,
) -> None:
    login(client, repo)
    widgets.row = LIVE

    async def failing(ctx, scoped, widget, *, action=None):  # type: ignore[no-untyped-def]
        return WidgetRun(error="the site answered 503")

    runner.run = failing  # type: ignore[method-assign]
    body = client.post(f"{_card()}/run", json={}).json()
    assert body["image_id"] == "img-old" and body["error"] == "the site answered 503"
    assert body["as_of"] == "2026-12-26T19:59:00Z" and body["ok_at"] == NOW.isoformat()


def test_a_busy_or_unapproved_widget_or_an_unknown_button_is_refused(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    widgets: FakeWidgets,
    runner: FakeRunner,
) -> None:
    login(client, repo)
    widgets.row = LIVE
    runner.refuse = WidgetBusy("airspace-sweep is already running; its result is on the way.")
    busy = client.post(f"{_card()}/run", json={})
    assert busy.status_code == 409 and "already running" in busy.json()["detail"]
    runner.refuse = WidgetRefused("airspace-sweep has no button 'launch'.")
    odd = client.post(f"{_card()}/run", json={"action": "launch"})
    assert odd.status_code == 422 and "no button" in odd.json()["detail"]
    runner.refuse = None
    widgets.row = ASKED
    waiting = client.post(f"{_card()}/run", json={})
    assert waiting.status_code == 409 and "waits for the owner" in waiting.json()["detail"]
    assert client.post(f"{_card()}/run", json={"action": "x" * 25}).status_code == 422


def test_refresh_without_a_sandbox_says_so(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    widgets: FakeWidgets,
) -> None:
    login(client, repo)
    widgets.row = LIVE
    client.app.state.widget_runner = None  # type: ignore[attr-defined]
    got = client.post(f"{_card()}/run", json={})
    assert got.status_code == 503 and "sandbox" in got.json()["detail"]


def test_only_the_owners_put_writes_values_each_checked(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    widgets: FakeWidgets,
) -> None:
    login(client, repo)
    widgets.row = LIVE
    got = client.put(f"{_card()}/controls", json={"values": {"radius": 45, "show": "low"}})
    assert got.status_code == 200
    assert got.json()["values"] == {"radius": 45, "show": "low", "note": ""}
    assert got.json()["ask"] == "What is inside 45 nm?"
    for bad, words in (
        ({"radius": 65}, "from 10 to 60"),
        ({"radius": 33}, "in steps of 5"),
        ({"show": "everything"}, "must be one of"),
        ({"note": "x" * 61}, "1 to 60"),
        ({"zoom": 2}, "no input named"),
    ):
        refused = client.put(f"{_card()}/controls", json={"values": bad})
        assert refused.status_code == 422 and words in refused.json()["detail"]
    assert widgets.row.control_values == {"radius": 45, "show": "low"}
    too_many = {f"v{i}": 1 for i in range(7)}
    assert client.put(f"{_card()}/controls", json={"values": too_many}).status_code == 422
    widgets.row = None
    assert client.put(f"{_card()}/controls", json={"values": {}}).status_code == 404


def test_a_put_on_a_widget_gone_between_its_reads_is_404(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    widgets: FakeWidgets,
) -> None:
    login(client, repo)
    widgets.row = LIVE

    async def gone(*a: Any, **kw: Any) -> None:
        return None

    widgets.set_values = gone  # type: ignore[method-assign]
    assert client.put(f"{_card()}/controls", json={"values": {}}).status_code == 404


def test_a_widget_its_chats_scope_cannot_read_is_404(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    widgets: FakeWidgets,
) -> None:
    """Found under the owner's context but not under its chat's narrowed one: the route never
    reaches past the scopes the chat runs with."""
    login(client, repo)
    widgets.row = LIVE

    async def hidden(*a: Any, **kw: Any) -> None:
        return None

    widgets.get = hidden  # type: ignore[method-assign]
    assert client.get(_card()).status_code == 404
