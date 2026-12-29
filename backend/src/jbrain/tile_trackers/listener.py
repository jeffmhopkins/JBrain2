"""The box listening for the owner's Tiles in the background (TILE_TRACKERS_PLAN.md T2).

It listens all the time: scan after scan of `SCAN_SECONDS` through the supervisor, pausing
only while a ring holds the radio (owner, 2026-12-28: a Tile at home is placed in seconds and
its leaving seen within minutes, where a short scan every two minutes took up to 20). It
matches each Tile advert
against the owner's keys, and records the owner's Tiles as `box` sightings. Nothing else is
kept: an advert that matches no key is dropped here, before any write. It does nothing until
a Tile is linked, and nothing while the owner's location switch is off or paused, the same
switch that stops their phone's fixes.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol, cast

import httpx
import structlog

from jbrain.db.session import SessionContext
from jbrain.tile_trackers import ids
from jbrain.tile_trackers.places import Spot
from jbrain.tile_trackers.sightings import Heard, SqlSightings

log = structlog.get_logger()

# The breath between one scan and the next; each scan is its own helper container.
INTERVAL = 2.0
# With nothing to scan for (no Tile linked, the switch off, a ring under way) it checks
# again this often instead.
IDLE = 60.0
# After a start, which is usually an update's restart: the radio can wait for it.
FIRST_WAIT = 60.0
SCAN_SECONDS = 20
BOX_PLACE = "Near the box"
# No adapter, or it would not start: looking again every scan would find the same, while a
# passing hiccup (a helper that timed out) shouldn't cost long.
NO_RADIO_REST = timedelta(minutes=15)
# A scan this long after the last one means the box stopped listening in between, so the
# silence before it says nothing (a ring holds it for half a minute, two at worst).
LISTEN_GAP = timedelta(minutes=3)


class RadioHold:
    """Someone else wants the radio (the debug console's scan): the listener stands aside
    for as long as any claim is held, so a scan from it gets the next turn."""

    def __init__(self) -> None:
        self._claims = 0

    def held(self) -> bool:
        return self._claims > 0

    @contextmanager
    def claim(self) -> Iterator[None]:
        self._claims += 1
        try:
            yield
        finally:
            self._claims -= 1


class _Store(Protocol):
    async def tile_trackers(self, ctx: SessionContext) -> list[dict[str, str]]: ...


class BoxListener:
    def __init__(
        self,
        *,
        store: _Store,
        sightings: SqlSightings,
        supervisor: Callable[[], httpx.AsyncClient],
        token: str,
        owner_ctx: Callable[[], Awaitable[SessionContext | None]],
        allowed: Callable[[SessionContext, datetime], Awaitable[bool]],
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        spot: Callable[[SessionContext], Awaitable[Spot | None]] | None = None,
        paused: Callable[[], bool] = lambda: False,
    ):
        self._store = store
        self._sightings = sightings
        self._supervisor = supervisor
        self._token = token
        self._owner_ctx = owner_ctx
        self._allowed = allowed
        self._now = now
        self._spot = spot
        self._paused = paused
        self._rest_until: datetime | None = None
        # Whether to try again soon: after a scan, and while a ring or another scan holds
        # the radio (so listening resumes as it ends); the loop idles otherwise.
        self.scanned = False
        # When the scans last ran unbroken from: silence before it isn't evidence of a Tile
        # leaving home (TilePlaces.box_silence). None until the first scan completes.
        self._last_scan: datetime | None = None
        self._listening_since: datetime | None = None

    async def tick(self) -> int:
        """One scan; how many of the owner's Tiles it recorded."""
        self.scanned = False
        if self._paused():
            self.scanned = True
            return 0
        ctx = await self._owner_ctx()
        if ctx is None:
            return 0
        if self._rest_until is not None and self._now() < self._rest_until:
            return 0
        linked = await self._store.tile_trackers(ctx)
        if not linked or not await self._allowed(ctx, self._now()):
            return 0
        scan = await self._scan()
        self.scanned = scan is not None
        if scan is None:
            return 0
        if scan.get("ok") is False:
            log.info("tile_listener.no_radio", error=str(scan.get("error", ""))[:200])
            self._rest_until = self._now() + NO_RADIO_REST
            self.scanned = False
            return 0
        # An unlink during the scan forgets every sighting; this scan must not undo it.
        linked = await self._store.tile_trackers(ctx)
        at = self._now()
        # Where the box is (Home), so its hearings land on the map; read once a scan.
        spot = await self._spot(ctx) if self._spot is not None else None
        if self._last_scan is None or at - self._last_scan > LISTEN_GAP:
            self._listening_since = at
        self._last_scan = at
        recorded = 0
        heard: set[str] = set()
        for tile in cast(list[dict[str, Any]], scan.get("tiles") or []):
            feed = cast(dict[str, str], tile.get("service_data") or {}).get("feed", "")
            owned = ids.match(feed, linked) if feed else None
            if owned is None:
                continue
            rssi = tile.get("rssi_max")
            await self._sightings.record(
                ctx,
                Heard(
                    tile_uuid=str(owned["tile_uuid"]),
                    source="box",
                    at=at,
                    rssi=rssi if isinstance(rssi, int) else None,
                    lat=spot.lat if spot else None,
                    lon=spot.lon if spot else None,
                    accuracy_m=spot.accuracy_m if spot else None,
                    place_name=BOX_PLACE,
                ),
            )
            recorded += 1
            heard.add(str(owned["tile_uuid"]))
        await self._sightings.box_silence(
            ctx, at, listening_since=self._listening_since or at, heard=frozenset(heard)
        )
        return recorded

    async def _scan(self) -> dict[str, Any] | None:
        try:
            resp = await self._supervisor().post(
                "/ble/scan",
                json={"seconds": SCAN_SECONDS},
                headers={"Authorization": f"Bearer {self._token}"},
                timeout=SCAN_SECONDS + 40.0,
            )
        except httpx.HTTPError as exc:
            log.info("tile_listener.scan_unreachable", error=type(exc).__name__)
            return None
        # 409: a scan from the debug console holds the radio; the next tick tries again.
        if resp.status_code != 200:
            log.info("tile_listener.scan_refused", status=resp.status_code)
            return None
        body = resp.json()
        return cast(dict[str, Any], body) if isinstance(body, dict) else None


async def run_tile_listener_loop(
    listener: BoxListener,
    *,
    interval: float = INTERVAL,
    idle: float = IDLE,
    first_wait: float = FIRST_WAIT,
) -> None:
    await asyncio.sleep(first_wait)
    while True:
        try:
            await listener.tick()
        except Exception as exc:  # noqa: BLE001 — the loop outlives every scan
            log.warning("tile_listener.tick_error", error=repr(exc))
        await asyncio.sleep(interval if listener.scanned else idle)
