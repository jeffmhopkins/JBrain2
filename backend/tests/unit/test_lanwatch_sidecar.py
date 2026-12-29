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


class Sharing:
    def __init__(self, on: bool = True) -> None:
        self.on = on
        self.asked: list[Any] = []

    async def sharing(self, ctx: Any, now: Any) -> Any:
        self.asked.append(ctx)
        return SimpleNamespace(allows=lambda _at: self.on)


class Watched:
    """The owner's watched devices, as the debug twin of the long poll reads them."""

    def __init__(self, *macs: str) -> None:
        self.macs = macs

    async def list(self, _ctx: Any) -> list[Any]:
        return [SimpleNamespace(mac=m) for m in self.macs]


OWNER_ID = "11111111-1111-4111-8111-111111111111"


@pytest.fixture(autouse=True)
def _owner(monkeypatch: pytest.MonkeyPatch) -> None:
    async def owner(_maker: Any) -> str:
        return OWNER_ID

    monkeypatch.setattr(debug_lanwatch, "owner_principal_id", owner)


def _request(token: bytes | None = b"lan-tok", sharing: bool = True) -> Any:
    return SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                lanwatch_secrets=Secrets(token),
                location_app_source=Sharing(sharing),
                session_maker=object(),
                lan_devices=Watched(MAC),
            )
        ),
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
    assert seen[0].read() == b'{"macs":["aa:bb:cc:dd:ee:01"],"hints":["10.0.0.5"],"sweep":true}'


async def test_a_fast_look_asks_for_a_short_settle_and_never_queues(replies) -> None:
    seen, _ = replies
    car = sidecar.for_app(_request().app.state, SETTINGS)
    await car.presence([MAC], ["10.0.0.5"], sweep=False, settle=1.5, wait=False)
    assert seen[0].read() == (
        b'{"macs":["aa:bb:cc:dd:ee:01"],"hints":["10.0.0.5"],"sweep":false,'
        b'"settle":1.5,"wait":false}'
    )
    body = debug_lanwatch.PresenceIn(macs=[MAC], hints=["10.0.0.5"], settle=2)
    await debug_lanwatch.lan_presence(_request(), SETTINGS, PRINCIPAL, body)
    assert b'"settle":2.0' in seen[1].read()
    with pytest.raises(ValueError):
        debug_lanwatch.PresenceIn(macs=[MAC], settle=0.1)


async def test_the_listeners_long_poll_and_its_debug_twin(replies) -> None:
    seen, box = replies
    box["reply"] = httpx.Response(200, json={"ok": True, "cursor": 2, "sightings": []})
    car = sidecar.for_app(_request().app.state, SETTINGS)
    assert (await car.seen([MAC], 1, 25))["cursor"] == 2
    assert seen[0].url.path == "/seen"
    assert seen[0].read() == b'{"macs":["aa:bb:cc:dd:ee:01"],"since":1,"timeout":25}'
    body = debug_lanwatch.SeenIn(macs=["AA-BB-CC-DD-EE-01"], timeout=3)
    await debug_lanwatch.lan_seen(_request(), SETTINGS, PRINCIPAL, body)
    assert seen[1].read() == b'{"macs":["aa:bb:cc:dd:ee:01"],"since":0,"timeout":3.0}'
    with pytest.raises(HTTPException) as err:
        await debug_lanwatch.lan_seen(
            _request(), SETTINGS, PRINCIPAL, debug_lanwatch.SeenIn(macs=["nope"])
        )
    assert err.value.status_code == 422
    # A MAC the owner doesn't watch is never registered with the listener.
    asked = len(seen)
    with pytest.raises(HTTPException) as err:
        await debug_lanwatch.lan_seen(
            _request(), SETTINGS, PRINCIPAL, debug_lanwatch.SeenIn(macs=[MAC, "6a0000000002"])
        )
    assert err.value.status_code == 422 and "watched" in str(err.value.detail)
    assert len(seen) == asked
    with pytest.raises(HTTPException) as err:
        await debug_lanwatch.lan_seen(_request(sharing=False), SETTINGS, PRINCIPAL, body)
    assert err.value.status_code == 409
    box["reply"] = httpx.Response(503, json={"error": "the listener can't hear the LAN"})
    with pytest.raises(HTTPException) as err:
        await debug_lanwatch.lan_seen(_request(), SETTINGS, PRINCIPAL, body)
    assert err.value.status_code == 503 and "can't hear" in str(err.value.detail)


async def test_presence_rests_while_location_sharing_is_off(replies) -> None:
    seen, _ = replies
    req = _request(sharing=False)
    with pytest.raises(HTTPException) as err:
        await debug_lanwatch.lan_presence(
            req, SETTINGS, PRINCIPAL, debug_lanwatch.PresenceIn(macs=[MAC])
        )
    assert err.value.status_code == 409 and "sharing is off" in str(err.value.detail)
    assert seen == []
    # Decided on the owner's own switch, not the console's made-up principal.
    assert req.app.state.location_app_source.asked[0].principal_id == OWNER_ID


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


@pytest.mark.parametrize(
    ("reply", "status", "words"),
    [
        (httpx.Response(400, json={"error": "each mac must be"}), 400, "each mac must be"),
        (httpx.Response(401, json={"error": "unauthorized"}), 502, "refused the api's token"),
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


# The watched devices' debug routes, against an in-memory store.


class FakeStore:
    def __init__(self) -> None:
        from datetime import UTC, datetime

        from jbrain.lanwatch.devices import Device, Span

        now = datetime.now(UTC)
        self.span = Span(now, now, None, None)
        self.devices: dict[str, Device] = {}
        self._Device = Device
        self._now = now

    async def list(self, ctx: Any) -> list[Any]:
        return list(self.devices.values())

    async def spans(self, ctx: Any, device_id: str, *, since: Any) -> list[Any]:
        return [self.span]

    async def add(self, ctx: Any, *, name: str, mac: str, offline_after_s: int, **push: bool):
        from jbrain.lanwatch.devices import DuplicateDeviceError

        if any(d.mac == mac for d in self.devices.values()):
            raise DuplicateDeviceError("that device is already watched")
        d = self._Device(
            str(len(self.devices) + 1), name, mac, None, offline_after_s,
            push["notify_offline"], push["notify_online"], None, None, None, self._now,
        )  # fmt: skip
        self.devices[d.id] = d
        return d

    async def update(self, ctx: Any, device_id: str, **kw: Any):
        from dataclasses import replace

        d = self.devices.get(device_id)
        if d is None:
            return None
        d = replace(d, **{k: v for k, v in kw.items() if v is not None})
        self.devices[device_id] = d
        return d

    async def remove(self, ctx: Any, device_id: str) -> bool:
        return self.devices.pop(device_id, None) is not None


def _with_store(store: Any) -> Any:
    return SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(lan_devices=store)), state=SimpleNamespace()
    )


async def test_debug_devices_add_list_change_remove() -> None:
    store = FakeStore()
    req = _with_store(store)
    body = debug_lanwatch.DeviceIn(name="  Jeff's   Pixel ", mac="6A-00-00-00-00-01", notify=True)
    added = await debug_lanwatch.lan_add_device(req, PRINCIPAL, body)
    assert added["mac"] == "6a:00:00:00:00:01" and added["name"] == "Jeff's Pixel"
    with pytest.raises(HTTPException) as err:
        await debug_lanwatch.lan_add_device(req, PRINCIPAL, body)
    assert err.value.status_code == 409
    listed = await debug_lanwatch.lan_devices(req, PRINCIPAL)
    assert listed["devices"][0]["online_s_24h"] >= 0 and len(listed["devices"][0]["spans"]) == 1
    assert listed["devices"][0]["notify_offline"] and listed["devices"][0]["notify_online"]
    patch = debug_lanwatch.DevicePatch(offline_after_s=60, name=" Phone ", notify_offline=False)
    changed = await debug_lanwatch.lan_change_device(req, PRINCIPAL, added["id"], patch)
    assert changed["offline_after_s"] == 60 and changed["name"] == "Phone"
    assert (changed["notify_offline"], changed["notify_online"]) == (False, True)
    with pytest.raises(HTTPException):
        await debug_lanwatch.lan_change_device(req, PRINCIPAL, "nope", patch)
    await debug_lanwatch.lan_remove_device(req, PRINCIPAL, added["id"])
    with pytest.raises(HTTPException) as err:
        await debug_lanwatch.lan_remove_device(req, PRINCIPAL, added["id"])
    assert err.value.status_code == 404


def test_debug_device_input_is_checked() -> None:
    from pydantic import ValidationError

    for bad in ({"name": " ", "mac": "6a0000000001"}, {"name": "x", "mac": "nope"}):
        with pytest.raises(ValidationError):
            debug_lanwatch.DeviceIn(**bad)  # pyright: ignore[reportArgumentType]
    with pytest.raises(ValidationError):
        debug_lanwatch.DeviceIn(name="x", mac="6a0000000001", offline_after_s=5)


class _Bag:
    pass


async def test_no_watch_on_this_box_is_a_503() -> None:
    req: Any = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()), state=_Bag())
    with pytest.raises(HTTPException) as err:
        await debug_lanwatch.lan_devices(req, PRINCIPAL)
    assert err.value.status_code == 503
