"""The debug Bluetooth scan route: a thin proxy that must say plainly when it cannot scan."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from starlette.requests import Request

from jbrain.api import debug
from jbrain.tile_trackers.listener import RadioHold
from tests.unit.fakes import FakeSettingsStore


class _Settings:
    supervisor_token = "t"


def _request(
    answer: httpx.Response | Exception, *more: httpx.Response
) -> tuple[Request, list[dict[str, Any]]]:
    calls: list[dict[str, Any]] = []
    answers = [answer, *more]

    class _Client:
        async def post(self, path: str, **kw: Any) -> httpx.Response:
            calls.append({"path": path, **kw, "held": app.state.tile_radio_hold.held()})
            now = answers[min(len(calls), len(answers)) - 1]
            if isinstance(now, Exception):
                raise now
            return now

    app = FastAPI()
    app.state.tile_radio_hold = RadioHold()
    app.state.supervisor_client = _Client()
    app.state.settings_store = FakeSettingsStore()
    req = Request({"type": "http", "app": app, "headers": [], "method": "POST", "path": "/"})
    return req, calls


def _resp(status: int, body: Any) -> httpx.Response:
    return httpx.Response(status, json=body, request=httpx.Request("POST", "http://s/ble/scan"))


async def test_passes_the_scan_through_and_sizes_the_timeout_to_it() -> None:
    req, calls = _request(_resp(200, {"ok": True, "tiles": [], "other_devices": 4}))

    out = await debug.ble_scan(debug.BleScanIn(seconds=20), req, _Settings(), None)  # type: ignore[arg-type]

    assert out == {
        "ok": True,
        "tiles": [],
        "other_devices": 4,
        "linked": False,
        "other_tiles": [],
    }
    (call,) = calls
    assert call["path"] == "/ble/scan"
    assert call["json"] == {"seconds": 20}
    assert call["headers"] == {"Authorization": "Bearer t"}
    assert call["timeout"] > 20
    # The listener stood aside while it ran, and resumes once it is done.
    assert call["held"] is True
    assert req.app.state.tile_radio_hold.held() is False


async def test_a_scan_waits_out_the_listeners_scan_under_way(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(debug, "DEBUG_SCAN_RETRY_S", 0.0)
    busy = _resp(409, {"detail": "a Bluetooth scan is already running"})
    req, calls = _request(busy, busy, _resp(200, {"ok": True, "tiles": []}))
    out = await debug.ble_scan(debug.BleScanIn(), req, _Settings(), None)  # type: ignore[arg-type]
    assert out["ok"] is True and len(calls) == 3


async def test_a_busy_radio_keeps_its_status_and_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(debug, "DEBUG_SCAN_BUDGET_S", 0.0)
    req, _ = _request(_resp(409, {"detail": "a Bluetooth scan is already running"}))
    with pytest.raises(HTTPException) as exc:
        await debug.ble_scan(debug.BleScanIn(), req, _Settings(), None)  # type: ignore[arg-type]
    assert exc.value.status_code == 409
    assert "already running" in str(exc.value.detail)


async def test_a_non_json_failure_still_says_something() -> None:
    bad = httpx.Response(502, text="", request=httpx.Request("POST", "http://s/ble/scan"))
    req, _ = _request(bad)
    with pytest.raises(HTTPException) as exc:
        await debug.ble_scan(debug.BleScanIn(), req, _Settings(), None)  # type: ignore[arg-type]
    assert exc.value.detail == "supervisor answered 502"


async def test_an_unreachable_supervisor_is_503() -> None:
    req, _ = _request(httpx.ConnectError("down"))
    with pytest.raises(HTTPException) as exc:
        await debug.ble_scan(debug.BleScanIn(), req, _Settings(), None)  # type: ignore[arg-type]
    assert exc.value.status_code == 503


def test_the_length_is_bounded() -> None:
    with pytest.raises(ValueError):
        debug.BleScanIn(seconds=600)
