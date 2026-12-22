"""The PWA's frame report (api/client_frames.py): logged as sent, owner-only, bounded."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from structlog.testing import capture_logs

from jbrain.api import client_frames
from jbrain.api.deps import current_principal, owner_only
from jbrain.auth.service import PrincipalInfo

READING: dict[str, Any] = {
    "turns": 60,
    "duration_ms": 9000,
    "frames": 500,
    "p50_ms": 16.7,
    "p95_ms": 33.4,
    "max_ms": 120.0,
    "over_50ms": 3,
}


def _app(kind: str | None) -> TestClient:
    app = FastAPI()
    app.include_router(client_frames.router, prefix="/api")
    who = PrincipalInfo(id="p1", kind=kind or "owner", label="p")
    if kind is None:
        app.dependency_overrides[owner_only] = lambda: who
    else:
        app.dependency_overrides[current_principal] = lambda: who
    return TestClient(app)


def test_a_reading_is_logged_for_the_debug_console() -> None:
    with capture_logs() as logs:
        r = _app(None).post("/api/client/stream-frames", json=READING)
    assert r.status_code == 204
    assert [e for e in logs if e["event"] == "client.stream_frames"] == [
        {"event": "client.stream_frames", "log_level": "info", **READING}
    ]


@pytest.mark.parametrize("bad", [{"frames": -1}, {"p95_ms": "slow"}, {"turns": 10**9}])
def test_a_malformed_reading_is_refused(bad: dict[str, Any]) -> None:
    r = _app(None).post("/api/client/stream-frames", json={**READING, **bad})
    assert r.status_code == 422


def test_only_the_owner_reports() -> None:
    assert _app("device").post("/api/client/stream-frames", json=READING).status_code == 403
