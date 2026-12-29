"""The box's background listen for the owner's Tiles: only theirs are recorded, and nothing
at all before a Tile is linked, while the location switch is off, or when the radio is busy."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from jbrain.db.session import SessionContext
from jbrain.tile_trackers import listener as listener_mod
from jbrain.tile_trackers.listener import BoxListener, run_tile_listener_loop
from jbrain.tile_trackers.sightings import Heard, metres, same_visit, signal_out
from tests.unit.test_tile_trackers import KEY, ROW, _advert

NOW = datetime(2026, 12, 27, 20, 0, tzinfo=UTC)
OWNER = SessionContext(principal_id="p", principal_kind="owner")


class _Store:
    def __init__(self, rows: list[dict[str, str]]) -> None:
        self.rows = rows

    async def tile_trackers(self, ctx: SessionContext) -> list[dict[str, str]]:
        return self.rows


class _Sightings:
    def __init__(self) -> None:
        self.heard: list[Heard] = []
        self.silences: list[datetime] = []
        self.listening: list[tuple[datetime, frozenset[str]]] = []

    async def record(self, ctx: SessionContext, heard: Heard) -> None:
        self.heard.append(heard)

    async def box_silence(
        self,
        ctx: SessionContext,
        now: datetime,
        *,
        listening_since: datetime,
        heard: frozenset[str] = frozenset(),
    ) -> None:
        self.silences.append(now)
        self.listening.append((listening_since, heard))


def _client(status: int, body: Any) -> tuple[httpx.AsyncClient, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handle(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(status, json=body)

    return httpx.AsyncClient(base_url="http://sup", transport=httpx.MockTransport(handle)), seen


def _listener(
    *,
    rows: list[dict[str, str]] | None = None,
    status: int = 200,
    body: Any = None,
    allowed: bool = True,
    owner: SessionContext | None = OWNER,
) -> tuple[BoxListener, _Sightings, list[httpx.Request]]:
    sightings = _Sightings()
    client, seen = _client(status, body if body is not None else {"tiles": []})

    async def owner_ctx() -> SessionContext | None:
        return owner

    async def allow(_ctx: SessionContext, _at: datetime) -> bool:
        return allowed

    lst = BoxListener(
        store=_Store([ROW] if rows is None else rows),
        sightings=sightings,  # pyright: ignore[reportArgumentType]
        supervisor=lambda: client,
        token="t",
        owner_ctx=owner_ctx,
        allowed=allow,
        now=lambda: NOW,
    )
    return lst, sightings, seen


def _scan(*feeds: str) -> dict[str, Any]:
    return {
        "tiles": [
            {"address": f"AA:{i}", "rssi_max": -60 - i, "service_data": {"feed": f}}
            for i, f in enumerate(feeds)
        ]
    }


async def test_only_the_owners_tiles_are_recorded() -> None:
    import base64

    stranger = base64.b64encode(b"\x01" * 16).decode()
    assert stranger != KEY
    lst, sightings, seen = _listener(body=_scan(_advert(4), _advert(4, key=stranger), ""))

    assert await lst.tick() == 1

    (heard,) = sightings.heard
    assert heard.tile_uuid == ROW["tile_uuid"] and heard.source == "box"
    assert heard.rssi == -60 and heard.at == NOW and heard.place_name == "Near the box"
    assert seen[0].headers["authorization"] == "Bearer t"


@pytest.mark.parametrize(
    "kw",
    [
        {"rows": []},
        {"allowed": False},
        {"owner": None},
        {"status": 409, "body": {"detail": "busy"}},
        {"body": [1]},
    ],
)
async def test_nothing_is_recorded_when_it_should_not_listen(kw: dict[str, Any]) -> None:
    lst, sightings, _ = _listener(**kw)
    assert await lst.tick() == 0
    assert sightings.heard == []


async def test_no_scan_runs_before_a_tile_is_linked_or_with_the_switch_off() -> None:
    for lst, _, seen in (_listener(rows=[]), _listener(allowed=False)):
        await lst.tick()
        assert seen == []


async def test_a_box_with_no_radio_rests_instead_of_scanning_every_tick() -> None:
    lst, _, seen = _listener(body={"ok": False, "error": "no adapter"})
    clock = [NOW]
    lst._now = lambda: clock[0]  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
    await lst.tick()
    assert lst.scanned is False  # the loop idles rather than breathing
    clock[0] = NOW + listener_mod.NO_RADIO_REST - timedelta(seconds=1)
    await lst.tick()
    assert len(seen) == 1
    clock[0] = NOW + listener_mod.NO_RADIO_REST
    await lst.tick()
    assert len(seen) == 2


async def test_the_listener_stands_aside_while_a_ring_holds_the_radio() -> None:
    lst, _, seen = _listener(body=_scan(_advert(4)))
    ringing = [True]
    lst._paused = lambda: ringing[0]  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
    # Not scanned, but tried again soon, so listening resumes as the ring ends.
    assert await lst.tick() == 0 and seen == [] and lst.scanned is True
    ringing[0] = False
    assert await lst.tick() == 1 and len(seen) == 1 and lst.scanned is True


async def test_an_unlink_during_the_scan_records_nothing() -> None:
    lst, sightings, _ = _listener(body=_scan(_advert(4)))
    store = lst._store  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
    calls = 0
    real = store.tile_trackers

    async def unlinked_after_first(ctx: SessionContext) -> list[dict[str, str]]:
        nonlocal calls
        calls += 1
        return await real(ctx) if calls == 1 else []

    store.tile_trackers = unlinked_after_first  # pyright: ignore[reportAttributeAccessIssue]
    assert await lst.tick() == 0
    assert sightings.heard == []


async def test_an_unreachable_supervisor_is_a_quiet_miss() -> None:
    def down(_r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no")

    lst, sightings, _ = _listener()
    lst._supervisor = lambda: httpx.AsyncClient(  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
        base_url="http://sup", transport=httpx.MockTransport(down)
    )
    assert await lst.tick() == 0


async def test_the_loop_waits_first_scans_back_to_back_and_outlives_a_failing_tick(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    class _Ticks:
        scanned = False

        async def tick(self) -> int:
            calls.append("tick")
            self.scanned = not self.scanned
            if not self.scanned:
                raise RuntimeError("x")
            return 0

    sleeps: list[float] = []

    async def fake_sleep(s: float) -> None:
        sleeps.append(s)
        if len(sleeps) > 3:
            raise asyncio.CancelledError

    monkeypatch.setattr(listener_mod.asyncio, "sleep", fake_sleep)
    with pytest.raises(asyncio.CancelledError):
        await run_tile_listener_loop(
            _Ticks(),  # pyright: ignore[reportArgumentType]
            interval=1,
            idle=50,
            first_wait=9,
        )
    # A scan is followed by a breath, a failed tick by an idle wait.
    assert sleeps[:4] == [9, 1, 50, 1] and calls[:3] == ["tick", "tick", "tick"]


def _row(**kw: Any) -> SimpleNamespace:
    base = {"first_at": NOW - timedelta(minutes=5), "last_at": NOW, "lat": None, "lon": None}
    return SimpleNamespace(**{**base, **kw})


def test_a_visit_is_extended_by_a_close_hearing_and_closed_by_a_gap_or_a_move() -> None:
    at_box = Heard(tile_uuid="t", source="box", at=NOW + timedelta(minutes=2))
    assert same_visit(_row(), at_box)
    late = Heard(tile_uuid="t", source="box", at=NOW + timedelta(minutes=20))
    assert not same_visit(_row(), late)
    here = {"lat": 40.0, "lon": -75.0}
    near = Heard(tile_uuid="t", source="phone", at=NOW, lat=40.0005, lon=-75.0)
    far = Heard(tile_uuid="t", source="phone", at=NOW, lat=40.01, lon=-75.0)
    assert same_visit(_row(**here), near)
    assert not same_visit(_row(**here), far)
    assert not same_visit(_row(), near)  # a place after "no place" is a new visit
    assert not same_visit(_row(), Heard(tile_uuid="t", source="box", at=NOW - timedelta(hours=1)))


def test_metres_is_roughly_right() -> None:
    assert 1100 < metres(40.0, -75.0, 40.01, -75.0) < 1120


def test_signal_is_only_for_a_recent_box_or_phone_hearing() -> None:
    net = _row(source="network", last_rssi=None)
    box = _row(source="box", last_rssi=-70)
    assert signal_out([net, box], NOW + timedelta(minutes=1)) == {
        "rssi": -70,
        "at": NOW.isoformat(),
        "by": "box",
    }
    assert signal_out([box], NOW + timedelta(minutes=30)) is None


async def test_the_box_places_its_hearings_at_home_when_home_is_saved() -> None:
    from jbrain.tile_trackers.places import Spot

    lst, sightings, _ = _listener(body=_scan(_advert(4)))

    async def home(_ctx: SessionContext) -> Spot | None:
        return Spot(lat=35.0, lon=-80.0, accuracy_m=120.0)

    lst._spot = home  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
    assert await lst.tick() == 1
    (heard,) = sightings.heard
    assert (heard.lat, heard.lon, heard.accuracy_m) == (35.0, -80.0, 120.0)
    assert sightings.silences == [NOW]


async def test_silence_counts_only_from_when_the_box_last_resumed_listening() -> None:
    from datetime import timedelta

    lst, sightings, _ = _listener(body=_scan(_advert(4)))
    await lst.tick()
    lst._now = lambda: NOW + timedelta(minutes=2)  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
    await lst.tick()
    lst._now = lambda: NOW + timedelta(hours=1)  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
    await lst.tick()
    lst._now = lambda: NOW + timedelta(hours=1, minutes=4)  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
    await lst.tick()
    since = [s for s, _ in sightings.listening]
    # Four minutes without a scan is past LISTEN_GAP: the count starts again.
    assert since == [NOW, NOW, NOW + timedelta(hours=1), NOW + timedelta(hours=1, minutes=4)]
    assert sightings.listening[0][1] == frozenset({ROW["tile_uuid"]})


@pytest.mark.parametrize("status", [409, 500])
async def test_a_refused_scan_idles_rather_than_retrying_at_once(status: int) -> None:
    lst, _, seen = _listener(status=status)
    assert await lst.tick() == 0 and len(seen) == 1
    assert lst.scanned is False
