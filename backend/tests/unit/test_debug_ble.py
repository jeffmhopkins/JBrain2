"""The debug Bluetooth scan route: a thin proxy that must say plainly when it cannot scan."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from starlette.requests import Request

from jbrain.api import debug
from tests.unit.fakes import FakeSettingsStore


class _Settings:
    supervisor_token = "t"


def _request(answer: httpx.Response | Exception) -> tuple[Request, list[dict[str, Any]]]:
    calls: list[dict[str, Any]] = []

    class _Client:
        async def post(self, path: str, **kw: Any) -> httpx.Response:
            calls.append({"path": path, **kw})
            if isinstance(answer, Exception):
                raise answer
            return answer

    app = FastAPI()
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


async def test_a_busy_radio_keeps_its_status_and_reason() -> None:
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
