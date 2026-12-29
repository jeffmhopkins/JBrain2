"""The api's client for the host-networked `lanwatch` sidecar, and its debug window.

What is pinned: the api presents `lanwatch.token` and never a missing one, the sidecar's own
refusal reaches the console with its words and status, and an unreachable or unconfigured
sidecar is a stated failure rather than a 500.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import HTTPException

from jbrain.api import debug_lanwatch
from jbrain.lanwatch import sidecar

MAC = "aa:bb:cc:dd:ee:01"
SETTINGS: Any = SimpleNamespace(lanwatch_url="http://host.docker.internal:19192")
NO_SIDECAR: Any = SimpleNamespace(lanwatch_url="")
PRINCIPAL: Any = SimpleNamespace(id="x", label="l", kind="capability_token")


class Secrets:
    def __init__(self, token: bytes | None) -> None:
        self.token = token

    def read(self, name: str) -> bytes | None:
        assert name == "lanwatch"
        return self.token


def _request(token: bytes | None = b"lan-tok") -> Any:
    return SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(lanwatch_secrets=Secrets(token))),
        state=SimpleNamespace(),
    )


@pytest.fixture
def replies(monkeypatch: pytest.MonkeyPatch):
    seen: list[httpx.Request] = []
    box: dict[str, Any] = {
        "reply": httpx.Response(
            200, json={"ok": True, "devices": [{"mac": MAC, "present": True, "ip": "10.0.0.5"}]}
        )
    }

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        reply = box["reply"]
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(sidecar, "_transport", httpx.MockTransport(handler))
    return seen, box


async def test_asks_with_the_minted_token(replies) -> None:
    seen, _ = replies
    body = debug_lanwatch.PresenceIn(macs=[MAC], hints=["10.0.0.5"])
    out = await debug_lanwatch.lan_presence(_request(), SETTINGS, PRINCIPAL, body)
    assert out["devices"][0]["present"] is True
    assert seen[0].headers["authorization"] == "Bearer lan-tok"
    assert seen[0].url.path == "/presence"
    assert seen[0].read() == b'{"macs":["aa:bb:cc:dd:ee:01"],"hints":["10.0.0.5"]}'


async def test_no_token_yet_never_calls(replies) -> None:
    seen, _ = replies
    with pytest.raises(HTTPException) as err:
        await debug_lanwatch.lan_presence(
            _request(None), SETTINGS, PRINCIPAL, debug_lanwatch.PresenceIn(macs=[MAC])
        )
    assert err.value.status_code == 503
    assert "not minted" in str(err.value.detail)
    assert seen == []


async def test_no_sidecar_configured() -> None:
    with pytest.raises(sidecar.LanwatchError, match="no lanwatch sidecar"):
        await sidecar.for_app(_request().app.state, NO_SIDECAR).presence([MAC])
    secrets: Any = Secrets(b"t")
    assert sidecar.LanwatchSidecar(secrets, "").configured is False


@pytest.mark.parametrize(
    ("reply", "status", "words"),
    [
        (httpx.Response(400, json={"error": "each mac must be"}), 400, "each mac must be"),
        (httpx.Response(401, json={"error": "unauthorized"}), 401, "refused the api's token"),
        (httpx.Response(503, text="boom"), 503, "boom"),
        (httpx.Response(429, json={"error": "a check is already running"}), 429, "already"),
    ],
)
async def test_refusals_keep_their_words(replies, reply, status, words) -> None:
    _, box = replies
    box["reply"] = reply
    with pytest.raises(HTTPException) as err:
        await debug_lanwatch.lan_presence(
            _request(), SETTINGS, PRINCIPAL, debug_lanwatch.PresenceIn(macs=[MAC])
        )
    assert err.value.status_code == status
    assert words in str(err.value.detail)


async def test_unreachable_and_odd_answers(replies) -> None:
    _, box = replies
    box["reply"] = httpx.ConnectError("no route")
    with pytest.raises(sidecar.LanwatchError, match="didn't answer"):
        await sidecar.for_app(_request().app.state, SETTINGS).presence([MAC])
    box["reply"] = httpx.Response(200, json=[1, 2])
    with pytest.raises(sidecar.LanwatchError, match="other than JSON"):
        await sidecar.for_app(_request().app.state, SETTINGS).presence([MAC])
    box["reply"] = httpx.Response(200, content=b"x" * (sidecar.MAX_RESPONSE_BYTES + 1))
    with pytest.raises(sidecar.LanwatchError, match="far more"):
        await sidecar.for_app(_request().app.state, SETTINGS).presence([MAC])
