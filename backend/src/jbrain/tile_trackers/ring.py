"""Ring one of the owner's Tiles from the box (TILE_TRACKERS_PLAN.md T4).

Two supervisor calls: a short scan to find the Tile's current address (it rotates; only the
owner's key tells which advert is his, `ids.match`), then the ring helper, handed that
address and the Tile's key (`supervisor/ble_ring.py`). The key leaves the api only for the
supervisor on the box's internal network, and is never logged or returned.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, cast

import httpx
import structlog

from jbrain.db.session import SessionContext
from jbrain.tile_trackers import ids

log = structlog.get_logger()

Status = Literal["rang", "not_heard", "busy", "limited", "no_radio", "failed", "not_linked"]

FIND_SECONDS = 8
RING_SECONDS = 8
# The listener scans 20 s at a time, back to back, and stands aside once a ring begins: a
# ring that lands mid-scan waits that one out (a slow box's helper can take 40 s).
BUSY_TRIES = 9
BUSY_WAIT_S = 6.0
# A ring is a sound in the house and holds the radio for half a minute, and Jerv reads web
# pages that could ask for one: a few an hour is all finding things needs.
RING_GAP_S = 20.0
RINGS_PER_HOUR = 10


class _Store(Protocol):
    async def tile_trackers(self, ctx: SessionContext) -> list[dict[str, str]]: ...


@dataclass(frozen=True)
class RingOutcome:
    status: Status
    name: str = ""
    detail: str = ""
    steps: list[str] = field(default_factory=list)


class TileRinger:
    def __init__(
        self,
        store: _Store,
        supervisor: Callable[[], httpx.AsyncClient | None],
        token: str,
        *,
        busy_wait_s: float = BUSY_WAIT_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._store = store
        self._supervisor = supervisor
        self._token = token
        self._busy_wait_s = busy_wait_s
        # One ring at a time from this api: a second would only find the radio busy.
        self._lock = asyncio.Lock()
        self._clock = clock
        # When rings that reached the Tile were asked for (the hourly cap), and when the last
        # attempt of any kind let the radio go (the gap, so a loop can't starve the listener).
        self._rings: list[float] = []
        self._last_end: float | None = None

    async def linked(self, ctx: SessionContext) -> list[dict[str, str]]:
        return await self._store.tile_trackers(ctx)

    def busy(self) -> bool:
        """A ring holds the radio: the box's listener stands aside until it ends."""
        return self._lock.locked()

    async def ring(
        self, ctx: SessionContext, tile_uuid: str, *, volume: str = "high"
    ) -> RingOutcome:
        rows = [r for r in await self._store.tile_trackers(ctx) if r["tile_uuid"] == tile_uuid]
        if not rows:
            return RingOutcome("not_linked", detail="That Tile isn't linked any more.")
        row = rows[0]
        if self._lock.locked():
            return RingOutcome("busy", row["name"], "another ring is under way")
        now = self._clock()
        self._rings = [t for t in self._rings if now - t < 3600]
        if self._last_end is not None and now - self._last_end < RING_GAP_S:
            return RingOutcome("busy", row["name"], "a ring just ran")
        if len(self._rings) >= RINGS_PER_HOUR:
            return RingOutcome("limited", row["name"])
        async with self._lock:
            try:
                return await self._ring_locked(row, volume)
            finally:
                self._last_end = self._clock()

    async def _ring_locked(self, row: dict[str, str], volume: str) -> RingOutcome:
        scan = await self._post("/ble/scan", {"seconds": FIND_SECONDS}, FIND_SECONDS + 40)
        if isinstance(scan, RingOutcome):
            return RingOutcome(scan.status, row["name"], scan.detail)
        if scan.get("ok") is False:
            return RingOutcome(
                "no_radio", row["name"], str(scan.get("error") or "the radio didn't start")
            )
        found = _find(scan, row)
        if found is None:
            return RingOutcome("not_heard", row["name"])
        address, address_type, tile = found
        heard = _heard_step(tile)
        body = {
            "address": address,
            "address_type": address_type,
            "auth_key": row["auth_key"],
            "volume": volume,
            "seconds": RING_SECONDS,
        }
        # Past the helper's own limit (seconds + 120): two long connects can take most of it.
        rang = await self._post("/ble/ring", body, RING_SECONDS + 150)
        if isinstance(rang, RingOutcome):
            return RingOutcome(rang.status, row["name"], rang.detail, [heard])
        steps = [heard, *(str(s) for s in cast(list[Any], rang.get("steps") or []))][:60]
        self._rings.append(self._clock())
        if rang.get("rang") is True:
            return RingOutcome("rang", row["name"], steps=steps)
        detail = str(rang.get("error") or "the Tile didn't take the ring")[:300]
        if "connected" not in steps and _held_elsewhere(tile):
            detail = f"{detail}; {HELD}"[:300]
        log.info("tile_ring.failed", detail=detail, steps=steps)
        return RingOutcome("failed", row["name"], detail, steps)

    async def _post(
        self, path: str, body: dict[str, Any], timeout_s: float
    ) -> dict[str, Any] | RingOutcome:
        client = self._supervisor()
        if client is None:
            return RingOutcome("no_radio", detail="the supervisor isn't running")
        for attempt in range(BUSY_TRIES):
            try:
                resp = await client.post(
                    path,
                    json=body,
                    headers={"Authorization": f"Bearer {self._token}"},
                    timeout=timeout_s,
                )
            except httpx.HTTPError as exc:
                return RingOutcome(
                    "failed", detail=f"supervisor unreachable ({type(exc).__name__})"
                )
            if resp.status_code == 409 and attempt < BUSY_TRIES - 1:
                await asyncio.sleep(self._busy_wait_s)
                continue
            if resp.status_code == 409:
                return RingOutcome("busy", detail="the Bluetooth radio stayed busy")
            if resp.status_code == 503:
                return RingOutcome("no_radio", detail="Bluetooth isn't set up on the box")
            if resp.status_code != 200:
                return RingOutcome("failed", detail=f"supervisor answered {resp.status_code}")
            parsed = resp.json()
            return cast(dict[str, Any], parsed) if isinstance(parsed, dict) else {}
        return RingOutcome("busy", detail="the Bluetooth radio stayed busy")


def _find(scan: dict[str, Any], row: dict[str, str]) -> tuple[str, str, dict[str, Any]] | None:
    """The address this Tile advertises from now, by its key, loudest first, with what
    the scan heard of it."""
    for tile in cast(list[dict[str, Any]], scan.get("tiles") or []):
        feed = cast(dict[str, str], tile.get("service_data") or {}).get("feed", "")
        if feed and ids.match(feed, [row]) is not None:
            kind = "public" if tile.get("address_type") == "public" else "random"
            return str(tile.get("address", "")), kind, tile
    return None


HELD = (
    "it never advertised as open to a connection, so another device, likely the Tile app"
    " on a phone, may be holding it"
)


def _count(tile: dict[str, Any], key: str) -> int | None:
    value = tile.get(key)
    return value if isinstance(value, int) else None


def _held_elsewhere(tile: dict[str, Any]) -> bool:
    """Heard, but never inviting a connection: a Tile takes one link at a time, so it is
    held by another device. An older supervisor counts neither, which says nothing."""
    return _count(tile, "connectable") == 0 and (_count(tile, "not_connectable") or 0) > 0


def _heard_step(tile: dict[str, Any]) -> str:
    """The scan's view of the Tile, first in the steps, so a failed ring shows whether
    the signal or the Tile's own state was the trouble."""
    rssi = tile.get("rssi_max")
    words = f"heard at {rssi} dBm" if isinstance(rssi, int) else "heard"
    yes, no = _count(tile, "connectable"), _count(tile, "not_connectable")
    if yes is not None and no is not None:
        words += f", {yes} of {yes + no} adverts open to a connection"
    return words


def outcome_text(out: RingOutcome) -> str:
    """The outcome in a sentence, the same for the agent and the Settings screen."""
    name = out.name or "That Tile"
    match out.status:
        case "rang":
            return f"{name} is ringing now (for about {RING_SECONDS} seconds)."
        case "not_heard":
            return (
                f"The box can't hear {name} right now, so it can't ring it. It has to be within"
                " Bluetooth range of the box (roughly inside the house)."
            )
        case "busy":
            return "The box's Bluetooth radio is busy. Try again in a minute."
        case "limited":
            return (
                f"The box has rung Tiles {RINGS_PER_HOUR} times in the last hour, so it won't"
                " ring again yet. The Tile app can ring it meanwhile."
            )
        case "no_radio":
            return f"The box's Bluetooth isn't working right now ({out.detail})."
        case "not_linked":
            return out.detail
        case _:
            return f"The box heard {name} but couldn't ring it: {out.detail}."
