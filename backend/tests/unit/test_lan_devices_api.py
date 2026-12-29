"""The owner's routes for the watched devices (`/api/lan-devices`), against an in-memory store.

What is pinned: each route reads and writes through the owner's own session, the list carries
the range's stretches and the last day's and week's time online, the wait's 60 s floor and the
name rules, Stop watching is a 404 the second time, a device's history read is bounded, and
the picker's sweep keeps only well-formed rows, marks the ones already watched, and turns a
sidecar failure into its words and status. The owner-only gate itself is one router-level
check over the real app.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from jbrain.api import debug_lanwatch, lan_devices
from jbrain.lanwatch import sidecar
from jbrain.lanwatch.devices import Device, DuplicateDeviceError, Span
from jbrain.lanwatch.watch import WatchStatus

OWNER: Any = SimpleNamespace(id="owner-1", label="me", kind="owner")
SETTINGS: Any = SimpleNamespace(lanwatch_url="http://host.docker.internal:19192")
NOW = datetime.now(UTC)


@pytest.fixture(autouse=True)
def _pinned_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    # NOW is fixed at import; a run that reaches these tests minutes later would drift.
    monkeypatch.setattr(lan_devices, "_now", lambda: NOW)


class Store:
    def __init__(self) -> None:
        self.devices: dict[str, Device] = {}
        self.history: dict[str, list[Span]] = {}
        self.ctxs: list[Any] = []
        self.since: list[datetime] = []

    def put(self, d: Device, spans: list[Span]) -> None:
        self.devices[d.id] = d
        self.history[d.id] = spans

    async def list(self, ctx: Any) -> list[Device]:
        self.ctxs.append(ctx)
        return list(self.devices.values())

    async def get(self, ctx: Any, device_id: str) -> Device | None:
        self.ctxs.append(ctx)
        return self.devices.get(device_id)

    async def spans(self, ctx: Any, device_id: str, *, since: datetime) -> list[Span]:
        self.since.append(since)
        return [
            s
            for s in self.history.get(device_id, [])
            if s.offline_at is None or s.offline_at >= since
        ]

    async def add(
        self,
        ctx: Any,
        *,
        name: str,
        mac: str,
        offline_after_s: int,
        notify_offline: bool,
        notify_online: bool,
    ):
        if any(d.mac == mac for d in self.devices.values()):
            raise DuplicateDeviceError("that device is already watched")
        d = _device(str(len(self.devices) + 1), name=name, mac=mac, wait=offline_after_s)
        d = replace(
            d,
            notify_offline=notify_offline,
            notify_online=notify_online,
            online=None,
            state_since=None,
            last_seen_at=None,
        )
        self.put(d, [])
        return d

    async def update(self, ctx: Any, device_id: str, **kw: Any) -> Device | None:
        d = self.devices.get(device_id)
        if d is None:
            return None
        d = replace(d, **{k: v for k, v in kw.items() if v is not None})
        self.devices[device_id] = d
        return d

    async def remove(self, ctx: Any, device_id: str) -> bool:
        self.history.pop(device_id, None)
        return self.devices.pop(device_id, None) is not None


def _device(
    did: str = "d1", *, name: str = "Jeff's Pixel", mac: str = "6a:00:00:00:00:01", wait=300
) -> Device:
    return Device(
        id=did,
        name=name,
        mac=mac,
        last_ip="192.168.1.54",
        offline_after_s=wait,
        notify_offline=True,
        notify_online=True,
        online=True,
        state_since=NOW - timedelta(hours=2),
        last_seen_at=NOW,
        created_at=NOW - timedelta(days=9),
    )


def _span(on_h: float, off_h: float | None) -> Span:
    on = NOW - timedelta(hours=on_h)
    off = None if off_h is None else NOW - timedelta(hours=off_h)
    return Span(on, off or NOW, off, None if off is None else off + timedelta(minutes=5))


def _req(store: Any, **state: Any) -> Any:
    return SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(lan_devices=store, **state)),
        state=SimpleNamespace(),
    )


async def test_the_list_carries_the_range_and_the_uptime() -> None:
    store = Store()
    store.put(_device(), [_span(2, None), _span(30, 28), _span(100, 99)])
    req = _req(store, lan_watch_status=WatchStatus("ok", NOW, NOW))
    day = await lan_devices.list_devices(req, OWNER)
    d = day["devices"][0]
    assert d["private"] is True and d["mac"] == "6a:00:00:00:00:01"
    assert len(d["spans"]) == 1
    assert 7190 <= d["online_s_24h"] <= 7210
    assert 7190 + 7200 + 3600 - 20 <= d["online_s_7d"] <= 7200 + 7200 + 3600 + 20
    assert day["watch"] == {"state": "ok", "at": NOW, "checked_at": NOW}
    week = await lan_devices.list_devices(req, OWNER, range="7d")
    assert len(week["devices"][0]["spans"]) == 3 and week["range"] == "7d"
    # Every read is the owner's own session, which RLS lets past the location firewall.
    assert {c.principal_kind for c in store.ctxs} == {"owner"}
    assert {c.principal_id for c in store.ctxs} == {"owner-1"}


async def test_no_watch_status_before_the_first_check() -> None:
    out = await lan_devices.list_devices(_req(Store()), OWNER)
    assert out == {"now": out["now"], "range": "24h", "devices": [], "watch": None}


async def test_add_change_remove() -> None:
    store = Store()
    req = _req(store)
    body = lan_devices.DeviceIn(name="  Quorra's   phone ", mac="AA-BB-CC-00-00-02")
    added = await lan_devices.add_device(req, OWNER, body)
    assert added["name"] == "Quorra's phone" and added["mac"] == "aa:bb:cc:00:00:02"
    assert added["private"] is True and added["offline_after_s"] == 300
    assert added["spans"] == [] and added["online"] is None
    # A new device pushes both ways unless told otherwise.
    assert (added["notify_offline"], added["notify_online"]) == (True, True)
    with pytest.raises(HTTPException) as err:
        await lan_devices.add_device(req, OWNER, body)
    assert err.value.status_code == 409
    patch = lan_devices.DevicePatch(offline_after_s=60, notify_online=False, name="Living room TV")
    changed = await lan_devices.change_device(req, OWNER, added["id"], patch)
    assert changed["offline_after_s"] == 60
    assert (changed["notify_offline"], changed["notify_online"]) == (True, False)
    assert changed["notify"] is True
    assert changed["name"] == "Living room TV"
    with pytest.raises(HTTPException) as err:
        await lan_devices.change_device(req, OWNER, "missing", patch)
    assert err.value.status_code == 404
    await lan_devices.remove_device(req, OWNER, added["id"])
    with pytest.raises(HTTPException) as err:
        await lan_devices.remove_device(req, OWNER, added["id"])
    assert err.value.status_code == 404


def test_input_is_checked() -> None:
    for bad in (
        {"name": " ", "mac": "a80000000001"},
        {"name": "x", "mac": "nope"},
        {"name": "x", "mac": "a80000000001", "offline_after_s": 59},
        {"name": "x" * 61, "mac": "a80000000001"},
    ):
        with pytest.raises(ValidationError):
            lan_devices.DeviceIn(**bad)  # pyright: ignore[reportArgumentType]
    with pytest.raises(ValidationError):
        lan_devices.DevicePatch(offline_after_s=30)
    with pytest.raises(ValidationError):
        lan_devices.DevicePatch(name="   ")
    assert lan_devices.DevicePatch().name is None
    assert lan_devices.private_mac("a8:00:00:00:00:01") is False


async def test_a_devices_history_is_bounded() -> None:
    store = Store()
    store.put(_device(), [_span(2, None), _span(30, 28)])
    req = _req(store)
    out = await lan_devices.device_spans(req, OWNER, "d1")
    assert len(out["spans"]) == 2
    assert abs((out["since"] - (out["now"] - timedelta(days=7))).total_seconds()) < 1
    far = await lan_devices.device_spans(req, OWNER, "d1", since=datetime(2001, 1, 1))
    assert far["since"] >= far["now"] - lan_devices.MAX_HISTORY - timedelta(seconds=1)
    recent = await lan_devices.device_spans(req, OWNER, "d1", since=NOW - timedelta(hours=3))
    assert len(recent["spans"]) == 1
    with pytest.raises(HTTPException) as err:
        await lan_devices.device_spans(req, OWNER, "missing")
    assert err.value.status_code == 404


async def test_no_watch_on_this_box_is_a_503() -> None:
    req: Any = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()), state=None)
    with pytest.raises(HTTPException) as err:
        await lan_devices.list_devices(req, OWNER)
    assert err.value.status_code == 503


# The picker's sweep.


class Secrets:
    def read(self, name: str) -> bytes | None:
        return b"lan-tok"


@pytest.fixture
def sweep(monkeypatch: pytest.MonkeyPatch):
    box: dict[str, Any] = {}
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return box["reply"]

    monkeypatch.setattr(sidecar, "_transport", httpx.MockTransport(handler))
    return box, seen


class Sharing:
    def __init__(self, on: bool = True) -> None:
        self.on = on
        self.asked: list[Any] = []

    async def sharing(self, ctx: Any, now: Any) -> Any:
        self.asked.append(ctx)
        return SimpleNamespace(allows=lambda _at: self.on)


@pytest.fixture(autouse=True)
def _owner(monkeypatch: pytest.MonkeyPatch) -> None:
    async def owner(_maker: Any) -> str:
        return "owner-1"

    monkeypatch.setattr(debug_lanwatch, "owner_principal_id", owner)


def _picker_req(store: Store, sharing: bool = True) -> Any:
    return _req(
        store,
        lanwatch_secrets=Secrets(),
        location_app_source=Sharing(sharing),
        session_maker=object(),
    )


async def test_discover_marks_the_watched_and_drops_the_malformed(sweep) -> None:
    box, seen = sweep
    box["reply"] = httpx.Response(
        200,
        json={
            "ok": True,
            "lan": {"iface": "wlan0", "address": "192.168.1.10", "prefix": 24},
            "gateway": "192.168.1.1",
            "devices": [
                {"ip": "192.168.1.54", "mac": "6A:00:00:00:00:01", "hostname": None},
                {"ip": "192.168.1.30", "mac": "a8:00:00:00:00:03", "hostname": "Samsung-TV"},
                {"ip": "192.168.1.31", "mac": "nope"},
                {"ip": "not-an-ip", "mac": "a8:00:00:00:00:06"},
                {"ip": "192.168.1.32", "mac": "a8:00:00:00:00:07", "hostname": "\x1b[31mtv\n"},
                {"mac": "a8:00:00:00:00:05"},
                "junk",
            ],
        },
    )
    store = Store()
    store.put(_device(), [])
    out = await lan_devices.discover(_picker_req(store), SETTINGS, OWNER)
    assert seen[0].url.path == "/discover"
    assert seen[0].headers["authorization"] == "Bearer lan-tok"
    assert out == {
        "devices": [
            {
                "ip": "192.168.1.54",
                "mac": "6a:00:00:00:00:01",
                "private": True,
                "hostname": None,
                "watched": "d1",
            },
            {
                "ip": "192.168.1.30",
                "mac": "a8:00:00:00:00:03",
                "private": False,
                "hostname": "Samsung-TV",
                "watched": None,
            },
            {
                "ip": "192.168.1.32",
                "mac": "a8:00:00:00:00:07",
                "private": False,
                "hostname": "[31mtv",
                "watched": None,
            },
        ],
        "address": "192.168.1.10",
        "gateway": "192.168.1.1",
    }
    # The debug twin answers the same, on the debug console's owner session.
    twin = await debug_lanwatch.lan_discover(_picker_req(store), SETTINGS, OWNER)
    assert twin == out


async def test_discover_failures_keep_their_words(sweep) -> None:
    box, _ = sweep
    box["reply"] = httpx.Response(429, json={"error": "a check is already running"})
    with pytest.raises(HTTPException) as err:
        await lan_devices.discover(_picker_req(Store()), SETTINGS, OWNER)
    assert err.value.status_code == 429 and "already" in str(err.value.detail)
    box["reply"] = httpx.Response(200, json={"ok": True})
    out = await lan_devices.discover(_picker_req(Store()), SETTINGS, OWNER)
    assert out == {"devices": [], "address": None, "gateway": None}


def test_the_routes_are_owner_only() -> None:
    from jbrain.api.deps import owner_only

    for r in lan_devices.router.routes:
        deps = {d.call for d in r.dependant.dependencies}  # pyright: ignore[reportAttributeAccessIssue]
        assert owner_only in deps, r.path  # pyright: ignore[reportAttributeAccessIssue]


async def test_discover_rests_while_location_sharing_is_off(sweep) -> None:
    _, seen = sweep
    req = _picker_req(Store(), sharing=False)
    for call in (
        lambda: lan_devices.discover(req, SETTINGS, OWNER),
        lambda: debug_lanwatch.lan_discover(req, SETTINGS, OWNER),
    ):
        with pytest.raises(HTTPException) as err:
            await call()
        assert err.value.status_code == 409 and "sharing is off" in str(err.value.detail)
    assert seen == []
    # No location source on the box fails closed too.
    bare = _req(Store(), lanwatch_secrets=Secrets())
    with pytest.raises(HTTPException):
        await lan_devices.discover(bare, SETTINGS, OWNER)


async def test_the_debug_discover_needs_an_owner(monkeypatch: pytest.MonkeyPatch, sweep) -> None:
    async def nobody(_maker: Any) -> None:
        return None

    monkeypatch.setattr(debug_lanwatch, "owner_principal_id", nobody)
    with pytest.raises(HTTPException) as err:
        await debug_lanwatch.lan_discover(_picker_req(Store()), SETTINGS, OWNER)
    assert err.value.status_code == 409


def test_a_name_of_control_characters_is_refused() -> None:
    with pytest.raises(ValidationError):
        lan_devices.DeviceIn(name="Jeff\x07s Pixel", mac="a80000000001")
    with pytest.raises(ValidationError):
        lan_devices.DevicePatch(name="TV\x1b[2J")
    with pytest.raises(ValidationError):
        lan_devices.DevicePatch(name="TV\ue000")
    # An emoji joined with a zero-width joiner is a name, not a control character.
    family = "\U0001f468\u200d\U0001f469\u200d\U0001f467 tablet"
    assert lan_devices.DevicePatch(name=family).name == family
    # Whitespace of any kind folds to one space rather than refusing.
    assert lan_devices.DevicePatch(name="Living\troom  TV").name == "Living room TV"


def test_the_legacy_notify_sets_both_ways_unless_one_is_named() -> None:
    # An older PWA sends only `notify`.
    assert lan_devices.DeviceIn(name="x", mac="6a0000000001", notify=False).pushes() == (
        False,
        False,
    )
    assert lan_devices.DeviceIn(name="x", mac="6a0000000001").pushes() == (True, True)
    named = lan_devices.DeviceIn(name="x", mac="6a0000000001", notify=False, notify_online=True)
    assert named.pushes() == (False, True)
    assert lan_devices.DevicePatch(notify=True).pushes() == (True, True)
    assert lan_devices.DevicePatch(notify_offline=False).pushes() == (False, None)
    assert lan_devices.DevicePatch().pushes() == (None, None)


async def test_an_older_pwas_switch_turns_both_ways_off() -> None:
    store = Store()
    req = _req(store)
    added = await lan_devices.add_device(
        req, OWNER, lan_devices.DeviceIn(name="TV", mac="00:11:22:33:44:55")
    )
    changed = await lan_devices.change_device(
        req, OWNER, added["id"], lan_devices.DevicePatch(notify=False)
    )
    assert (changed["notify_offline"], changed["notify_online"]) == (False, False)
