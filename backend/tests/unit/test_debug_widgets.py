"""The debug token's read-only window on widgets and watches (WIDGETS_PLAN.md §7, W4), with the
repos faked: the token gate, the box with no owner or no repos, and each line of `why` a watch
will or won't run next. Its SQL and firewall are tests/integration/test_widget_tasks_pg.py."""

from __future__ import annotations

import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from jbrain.agent.watches import Listed, Watch
from jbrain.agent.widgets import Source, Widget
from jbrain.api import debug_widgets
from tests.unit.test_debug_api import _auth, _state, debug_client  # noqa: F401 - fixture

SID = "6f1c1f9e-0000-4000-8000-000000000001"
WID = "6f1c1f9e-0000-4000-8000-0000000000aa"


def _watch(**kw: Any) -> Watch:
    now = datetime.now(UTC)
    base: dict[str, Any] = {
        "id": "w-1",
        "session_id": SID,
        "widget_id": WID,
        "every_seconds": 120,
        "expires_at": now + timedelta(hours=2),
        "fire_at": now + timedelta(seconds=90),
        "created_at": now,
        "approved_at": now,
    }
    return Watch(**(base | kw))


class _Widgets:
    def __init__(self) -> None:
        self.rows = [
            (
                Widget(
                    id=WID,
                    session_id=SID,
                    name="airspace-sweep",
                    sources=(Source("near.json", "https://api.adsb.lol/v2/point/1/2/30"),),
                    code="print(1)",
                    approved_at=datetime.now(UTC),
                    last_error="y" * 300,
                    last_result={"as_of": "2026-12-26T19:59:00Z"},
                ),
                "Launch night",
                "general",
            )
        ]

    async def listed(self, ctx: Any, *, limit: int) -> list[Any]:
        assert ctx.principal_kind == "owner" and ctx.principal_id == "owner-1"
        return self.rows[:limit]


class _Watches:
    def __init__(self, *rows: Watch) -> None:
        self.rows = list(rows)

    async def listed(self, ctx: Any, *, now: datetime, ended_since: Any = None, limit: int = 50):  # type: ignore[no-untyped-def]
        assert ctx.principal_kind == "owner"
        rows = [Listed(w, "Launch night", "jerv", "airspace-sweep", "general") for w in self.rows]
        if ended_since is None:
            rows = [r for r in rows if r.watch.open]
        return rows[:limit]


@pytest.fixture(autouse=True)
def _owner(monkeypatch: pytest.MonkeyPatch) -> None:
    async def owner(maker: Any) -> str:
        return "owner-1"

    monkeypatch.setattr(debug_widgets, "owner_principal_id", owner)


def _install(client: TestClient, *watches: Watch) -> None:
    state = _state(client)
    state.widgets = _Widgets()
    state.watches = _Watches(*watches)


def test_needs_a_token(debug_client: tuple[TestClient, str]) -> None:  # noqa: F811
    client, _ = debug_client
    _install(client, _watch())
    for path in ("/api/debug/widgets", "/api/debug/watches"):
        assert client.get(path).status_code == 401
        assert client.get(path, headers=_auth("not-a-key")).status_code == 401
    # Read only: no write verb is mounted on either.
    assert client.post("/api/debug/watches", headers=_auth("x")).status_code in (401, 405)


def test_a_box_with_no_owner_or_no_repos_says_so(
    debug_client: tuple[TestClient, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, key = debug_client
    state = _state(client)
    state.widgets = None
    assert client.get("/api/debug/widgets", headers=_auth(key)).status_code == 503
    state.widgets = _Widgets()
    state.watches = None
    assert client.get("/api/debug/watches", headers=_auth(key)).status_code == 503

    async def nobody(maker: Any) -> None:
        return None

    monkeypatch.setattr(debug_widgets, "owner_principal_id", nobody)
    assert client.get("/api/debug/widgets", headers=_auth(key)).status_code == 409
    assert client.get("/api/debug/watches", headers=_auth(key)).status_code == 409


def test_widgets_show_hosts_not_addresses_and_clip_errors(
    debug_client: tuple[TestClient, str],  # noqa: F811
) -> None:
    client, key = debug_client
    _install(client)
    body = client.get("/api/debug/widgets", headers=_auth(key)).json()
    assert body["max_per_chat"] == 5
    [row] = body["widgets"]
    assert row["sources"] == [{"name": "near.json", "host": "api.adsb.lol"}]
    assert len(row["last_error"]) == debug_widgets.CLIP + 1 and row["as_of"].startswith("2026")
    assert row["chat"] == {"id": SID, "title": "Launch night"}
    assert row["schedule"] is None and row["next_run_at"] is None
    assert row["schedule_failures"] == 0
    assert client.get("/api/debug/widgets?limit=500", headers=_auth(key)).status_code == 422


def test_each_watch_says_why_it_will_or_wont_run_next(
    debug_client: tuple[TestClient, str],  # noqa: F811
) -> None:
    client, key = debug_client
    now = datetime.now(UTC)
    running = _watch(
        alert_state={
            "N100DZ": {"fired": "wake", "last_push": now.isoformat(), "last_wake": "garbled"},
            "old": {"fired": "push", "last_push": (now - timedelta(hours=1)).isoformat()},
        },
        alert_day=now.date(),
        pushes_today=2,
        wakes_today=4,
    )
    rows = [
        running,
        replace(running, id="due", fire_at=now - timedelta(seconds=5), alert_state={}),
        replace(running, id="failing", failures_in_row=3, last_error="z" * 500),
        replace(running, id="paused", paused_at=now),
        replace(running, id="asking", approved_at=None, proposed_at=now),
        replace(running, id="stopped", canceled_at=now, outcome="skipped"),
        replace(running, id="lapsed", expires_at=now - timedelta(minutes=1)),
    ]
    _install(client, *rows)
    body = client.get("/api/debug/watches", headers=_auth(key)).json()
    why = {r["id"]: r["why"] for r in body["watches"]}
    assert why["w-1"].startswith("next run") and why["w-1"].endswith("every 120 s")
    assert why["due"].startswith("due now")
    assert "failing 3 runs in a row: retries every 300 s" in why["failing"]
    assert why["paused"] == "paused"
    assert why["asking"].startswith("waits for the owner's Allow")
    assert why["stopped"] == "ended (skipped)"
    assert why["lapsed"] == "ended (past its end, not swept yet)"
    # The caps count only what still holds a place.
    assert body["caps"]["on_box"] == {"open": 5, "max": 10}
    assert body["caps"]["per_chat"] == {"open": {SID: 5}, "max": 3}
    first = next(r for r in body["watches"] if r["id"] == "w-1")
    keys = first["alert_keys"]
    # A level fired within the cooldown says when it ends; one long past, or unreadable, doesn't.
    assert set(keys["N100DZ"]["cooling_until"]) == {"push"}
    assert keys["old"]["cooling_until"] == {}
    if first["today"]["day"] == now.date().isoformat():
        assert first["today"]["pushes_left"] == 10 and first["today"]["wakes_left"] == 0
    failing = next(r for r in body["watches"] if r["id"] == "failing")
    assert failing["failing"] is True and len(failing["last_error"]) == debug_widgets.CLIP + 1
    stopped = next(r for r in body["watches"] if r["id"] == "stopped")
    assert stopped["ended_at"] == now.isoformat()
    bad = client.get("/api/debug/watches?ended_hours=1000", headers=_auth(key))
    assert bad.status_code == 422


def test_an_error_names_hosts_not_addresses_and_drops_the_stderr_tail(
    debug_client: tuple[TestClient, str],  # noqa: F811
) -> None:
    client, key = debug_client
    leaky = "source near.json (https://api.x/v1/point?key=SECRET&lat=34.6): 403"
    _install(client, _watch(last_error=leaky))
    state = _state(client)
    w, title, domain = state.widgets.rows[0]
    crash = "the code failed: exit 1\nstderr: Traceback ... heart_rate=171 for Quorra"
    state.widgets.rows = [(replace(w, last_error=crash), title, domain)]
    got = client.get("/api/debug/watches", headers=_auth(key)).json()["watches"][0]["last_error"]
    assert got == "source near.json (api.x): 403"
    assert "SECRET" not in got and "/v1" not in got
    wrow = client.get("/api/debug/widgets", headers=_auth(key)).json()["widgets"][0]
    assert wrow["last_error"] == "the code failed"
    assert debug_widgets._redact(None) is None


@pytest.mark.parametrize(
    ("error", "want"),
    [
        (
            "source a (https://api.weather.gov/points/34.6,-118.1?key=SECRET): 403",
            "source a (api.weather.gov): 403",
        ),
        ("source a (https://h.io/x;jsessionid=SECRET?k=1): 500", "source a (h.io): 500"),
        ("source a (https://h.io/a[0]?key=SECRET): 404", "source a (h.io): 404"),
        ("source a (https://h.io/s?q=(x)&key=SECRET): 404", "source a (h.io): 404"),
        ("source a (https://h.io/s?q=it's&key=SECRET): 404", "source a (h.io): 404"),
        ("source a (HTTPS://H.io/p?key=SECRET): 404", "source a (H.io): 404"),
        ("source a (https://u:SECRET@h.io/p): 404", "source a (h.io): 404"),
        ("redirected to http://[::1]:8/p?key=SECRET", "redirected to [::1]"),
        ("redirected to https://[::1/p?key=SECRET", "redirected to <address>"),
        (
            "the code failed: line 4: ValueError: hr=SECRET\nstderr: SECRET",
            "the code failed (ValueError)",
        ),
        (
            "the code failed: StopIteration: PatientHIVError (line 3)",
            "the code failed (StopIteration)",
        ),
        ("the code failed: exit 1", "the code failed"),
        ("stdout is not JSON: 'SECRET'. Print one JSON object.", "stdout is not JSON"),
    ],
)
def test_the_redaction_keeps_where_it_failed_and_drops_the_data(error: str, want: str) -> None:
    got = debug_widgets._redact(error)
    assert got == want
    assert got is not None and "SECRET" not in got


def test_a_long_hostile_address_is_cut_before_the_patterns_run() -> None:
    started = time.monotonic()
    got = debug_widgets._redact("redirected to http://h/" + ")" * 30000 + "a); SECRET")
    assert time.monotonic() - started < 0.5
    assert got is not None and got.startswith("redirected to h)") and "SECRET" not in got
