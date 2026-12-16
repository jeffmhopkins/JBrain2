"""The debug token's window on the nightly tool-use review: status, the report as Markdown, and
the job's three controls (run now, write a report now, switch the night off or on)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from jbrain.toolreview import nightly
from jbrain.toolreview.repo import Report
from tests.unit.fakes import FakeSettingsStore
from tests.unit.test_debug_api import _auth, _state, debug_client  # noqa: F401 - fixture
from tests.unit.test_toolreview_nightly import _conv, _Repo, _Router, _row, _runner

_BASE = "/api/debug/tool-review"


@pytest.fixture(autouse=True)
def _owner(monkeypatch: pytest.MonkeyPatch) -> None:
    async def owner(maker: Any) -> str:
        return "owner-1"

    monkeypatch.setattr(nightly, "owner_principal_id", owner)


def _install(client: TestClient, repo: _Repo, store: FakeSettingsStore | None = None) -> Any:
    runner = _runner(repo, _Router(), store or FakeSettingsStore())
    _state(client).tool_review = runner
    return runner


def test_needs_a_token(debug_client: tuple[TestClient, str]) -> None:  # noqa: F811
    client, _ = debug_client
    _install(client, _Repo())
    assert client.get(_BASE).status_code == 401
    assert client.get(f"{_BASE}/report").status_code == 401
    assert client.post(f"{_BASE}/run").status_code == 401
    assert client.post(f"{_BASE}/enabled", json={"enabled": False}).status_code == 401


def test_status_and_report(debug_client: tuple[TestClient, str]) -> None:  # noqa: F811
    client, key = debug_client
    repo = _Repo(convs=[_conv()])
    _install(client, repo)
    status = client.get(_BASE, headers=_auth(key)).json()
    assert status["enabled"] is True and status["local_model"] == "qwen4"
    assert status["pending_conversations"] == 1 and status["latest_report"] is None
    assert client.get(f"{_BASE}/report", headers=_auth(key)).status_code == 404
    report = Report(
        date(2026, 12, 7), date(2026, 12, 13), "# R", {"calls": 3}, None, datetime.now(UTC)
    )
    repo.stored[report.week_start] = report
    got = client.get(f"{_BASE}/report", headers=_auth(key))
    assert got.status_code == 200 and got.text == "# R"
    assert client.get(f"{_BASE}/report?week=2026-12-07", headers=_auth(key)).text == "# R"
    assert client.get(f"{_BASE}/report?week=2026-11-30", headers=_auth(key)).status_code == 404
    listed = client.get(f"{_BASE}/reports", headers=_auth(key)).json()
    assert [r["week_start"] for r in listed] == ["2026-12-07"]
    latest = client.get(_BASE, headers=_auth(key)).json()["latest_report"]
    assert latest["week_start"] == "2026-12-07" and latest["stats"] == {"calls": 3}
    assert (
        "tool_review.read" in client.get("/api/debug/whoami", headers=_auth(key)).json()["scopes"]
    )


def test_run_now_and_switch(debug_client: tuple[TestClient, str]) -> None:  # noqa: F811
    client, key = debug_client
    store = FakeSettingsStore()
    runner = _install(client, _Repo(), store)
    assert client.post(f"{_BASE}/run", headers=_auth(key)).status_code == 202
    off = client.post(f"{_BASE}/enabled", json={"enabled": False}, headers=_auth(key))
    assert off.json() == {"enabled": False} and store.values[nightly.ENABLED_KEY] is False
    assert client.get(_BASE, headers=_auth(key)).json()["enabled"] is False
    runner.launch = lambda work: work.close() or False
    assert client.post(f"{_BASE}/run", headers=_auth(key)).status_code == 409
    assert client.post(f"{_BASE}/report", headers=_auth(key)).status_code == 409


def test_build_report_now_snaps_to_monday(debug_client: tuple[TestClient, str]) -> None:  # noqa: F811
    client, key = debug_client
    repo = _Repo(week_rows=[_row(9)])
    runner = _install(client, repo)
    launched: list[Any] = []
    runner.launch = lambda work: launched.append(work) or True
    got = client.post(f"{_BASE}/report?week=2026-12-10&deliver=false", headers=_auth(key))
    assert got.status_code == 202 and got.json() == {"week_start": "2026-12-07"}
    (work,) = launched
    work.close()


def test_absent_runner_or_owner(
    debug_client: tuple[TestClient, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, key = debug_client
    _state(client).tool_review = None
    assert client.get(_BASE, headers=_auth(key)).status_code == 503

    async def none(maker: Any) -> None:
        return None

    monkeypatch.setattr(nightly, "owner_principal_id", none)
    _install(client, _Repo())
    assert client.get(_BASE, headers=_auth(key)).status_code == 409
