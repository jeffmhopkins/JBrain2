"""The debug token's window on the tool-use review: its state, the report as Markdown, and the
two writes, which only queue the review's own workflow jobs (review now, rewrite a report)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from jbrain.api import debug_toolreview
from jbrain.toolreview.nightly import REPORT_ACTION, REPORT_TRIGGER_ID, REVIEW_TRIGGER_ID
from jbrain.toolreview.repo import Report
from jbrain.workflow import scheduler
from tests.unit.test_debug_api import _auth, _state, debug_client  # noqa: F401 - fixture
from tests.unit.test_toolreview_nightly import _conv, _Repo, _Router

_BASE = "/api/debug/tool-review"


@pytest.fixture(autouse=True)
def _owner(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, Any]]:
    async def owner(maker: Any) -> str:
        return "owner-1"

    jobs: list[tuple[str, Any]] = []

    async def enqueue(maker: Any, ctx: Any, kind: str, payload: dict[str, Any]) -> str:
        jobs.append((kind, payload))
        return f"job-{len(jobs)}"

    async def fire(maker: Any, registry: Any, trigger_id: str, *, require_manual: bool) -> Any:
        assert require_manual
        if trigger_id == "off":
            raise scheduler.ScheduleResolutionError("trigger is disabled")
        jobs.append(("fire", trigger_id))
        return scheduler.FiredTrigger(trigger_id=trigger_id, pipeline="p", job_ids=["j"])

    monkeypatch.setattr(debug_toolreview, "owner_principal_id", owner)
    monkeypatch.setattr(debug_toolreview.queue, "enqueue", enqueue)
    monkeypatch.setattr(debug_toolreview.scheduler, "fire_trigger", fire)
    return jobs


def _install(client: TestClient, repo: _Repo, provider: str = "local") -> None:
    state = _state(client)
    state.tool_review_repo = repo
    state.llm_router = _Router(provider=provider)


def test_needs_a_token(debug_client: tuple[TestClient, str]) -> None:  # noqa: F811
    client, _ = debug_client
    _install(client, _Repo())
    assert client.get(_BASE).status_code == 401
    assert client.get(f"{_BASE}/report").status_code == 401
    assert client.post(f"{_BASE}/run").status_code == 401
    assert client.post(f"{_BASE}/report").status_code == 401


def test_status_and_report(debug_client: tuple[TestClient, str]) -> None:  # noqa: F811
    client, key = debug_client
    repo = _Repo(convs=[_conv()])
    _install(client, repo)
    status = client.get(_BASE, headers=_auth(key)).json()
    assert status["local_model"] == "qwen4"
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
    _install(client, repo, provider="offbox")
    assert client.get(_BASE, headers=_auth(key)).json()["local_model"] is None


def test_the_writes_fire_the_automations_or_queue_a_custom_rewrite(
    debug_client: tuple[TestClient, str],  # noqa: F811
    _owner: list[tuple[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, key = debug_client
    _install(client, _Repo())
    run = client.post(f"{_BASE}/run", headers=_auth(key))
    assert run.status_code == 202 and run.json() == {"job_ids": ["j"]}
    report = client.post(f"{_BASE}/report?week=2026-12-10&deliver=false", headers=_auth(key))
    assert report.status_code == 202 and report.json() == {"job_ids": ["job-2"]}
    assert client.post(f"{_BASE}/report", headers=_auth(key)).status_code == 202
    assert _owner == [
        ("fire", REVIEW_TRIGGER_ID),
        (REPORT_ACTION, {"deliver": False, "week": "2026-12-10"}),
        ("fire", REPORT_TRIGGER_ID),
    ]
    monkeypatch.setattr(debug_toolreview, "REVIEW_TRIGGER_ID", "off")
    off = client.post(f"{_BASE}/run", headers=_auth(key))
    assert off.status_code == 409 and "disabled" in off.json()["detail"]


def test_absent_repo_or_owner(
    debug_client: tuple[TestClient, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, key = debug_client
    _state(client).tool_review_repo = None
    assert client.get(_BASE, headers=_auth(key)).status_code == 503
    assert client.post(f"{_BASE}/run", headers=_auth(key)).status_code == 503

    async def none(maker: Any) -> None:
        return None

    monkeypatch.setattr(debug_toolreview, "owner_principal_id", none)
    _install(client, _Repo())
    assert client.get(_BASE, headers=_auth(key)).status_code == 409
