"""The phone's "cast this briefing" (api/cast_notices.py `/cast/briefing`) over a fake briefing
service: owner-only, the job answered at once and read back by id, a report with nothing to say
refused at the door. The build itself is test_cast_briefing's."""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from jbrain.auth import service as auth_service
from jbrain.cast.briefing import Job
from jbrain.cast.service import CastRefused
from jbrain.config import Settings
from jbrain.main import create_app
from tests.unit.fakes import FakeAuthRepo


class FakeBriefings:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.jobs: dict[str, Job] = {}

    def start(self, **kw: Any) -> Job:
        if "nothing" in kw["report_md"]:
            raise CastRefused("nothing_to_say")
        self.calls.append(kw)
        job = Job(
            id="job-1",
            title=kw["title"] or "News briefing",
            tv_id=kw["tv_id"],
            sender=kw["sender"],
            started_at=datetime.now(UTC),
            total=2,
            titles=["Intro", "Weather"],
        )
        self.jobs[job.id] = job
        return job

    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    def cancel(self, job_id: str) -> Job | None:
        job = self.jobs.get(job_id)
        if job is not None:
            job.state, job.why = "failed", "cancelled"
        return job


def _app() -> Any:
    return create_app(
        Settings(secure_cookies=False, database_url="postgresql+asyncpg://nobody@localhost:1/n")
    )


@pytest.fixture
def client() -> Iterator[tuple[TestClient, FakeBriefings]]:
    app = _app()
    with TestClient(app) as c:
        app.state.auth_repo = FakeAuthRepo()
        key = asyncio.run(auth_service.rotate_owner_key(app.state.auth_repo))
        c.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
        fake = FakeBriefings()
        app.state.briefing_casts = fake
        yield c, fake


def test_every_route_needs_the_owner() -> None:
    app = _app()
    with TestClient(app) as anon:
        app.state.auth_repo = FakeAuthRepo()
        assert anon.post("/api/cast/briefing", json={}).status_code == 401
        assert anon.get("/api/cast/briefing/job-1").status_code == 401
        assert anon.delete("/api/cast/briefing/job-1").status_code == 401


def test_a_briefing_starts_and_is_followed_by_id(client: tuple[TestClient, FakeBriefings]) -> None:
    c, fake = client
    resp = c.post(
        "/api/cast/briefing",
        json={"tv_id": "tv-den", "report_md": "## Weather\nRain.", "title": "Daily news"},
    )
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert body["id"] == "job-1" and body["state"] == "speaking" and body["total"] == 2
    assert fake.calls == [
        {
            "report_md": "## Weather\nRain.",
            "title": "Daily news",
            "tv_id": "tv-den",
            "sender": "owner",
        }
    ]
    job = fake.jobs["job-1"]
    job.state, job.notice_id, job.chapters = "cast", "n-1", [5.0, 40.2]
    got = c.get("/api/cast/briefing/job-1").json()
    assert got["state"] == "cast" and got["notice_id"] == "n-1" and got["chapters"] == [5.0, 40.2]


def test_a_briefing_is_called_off(client: tuple[TestClient, FakeBriefings]) -> None:
    c, _ = client
    c.post("/api/cast/briefing", json={"tv_id": "t", "report_md": "Hi."})
    got = c.delete("/api/cast/briefing/job-1")
    assert got.status_code == 200 and got.json()["why"] == "cancelled"
    assert c.delete("/api/cast/briefing/nope").status_code == 404


def test_unknown_job_and_nothing_to_say(client: tuple[TestClient, FakeBriefings]) -> None:
    c, _ = client
    assert c.get("/api/cast/briefing/nope").status_code == 404
    resp = c.post("/api/cast/briefing", json={"tv_id": "t", "report_md": "nothing"})
    assert resp.status_code == 422 and resp.json()["detail"]["reason"] == "nothing_to_say"
    assert c.post("/api/cast/briefing", json={"tv_id": "t", "report_md": ""}).status_code == 422


def test_no_service_is_unavailable() -> None:
    app = _app()
    with TestClient(app) as c:
        app.state.auth_repo = FakeAuthRepo()
        key = asyncio.run(auth_service.rotate_owner_key(app.state.auth_repo))
        c.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
        app.state.briefing_casts = None
        resp = c.post("/api/cast/briefing", json={"tv_id": "t", "report_md": "Hi."})
        assert resp.status_code == 503
