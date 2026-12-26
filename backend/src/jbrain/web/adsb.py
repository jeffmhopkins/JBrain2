"""Live aircraft positions from free, keyless ADS-B aggregators, backing jerv's `flight_track`.

Why this exists: Flightradar24 and FlightAware draw the live dot with WebGL, so a fetch reads
only a "your browser is not supported" page and a research turn ended telling the owner to open
the app themselves (2026-12-26, a launch-window watch on two light aircraft). The community
aggregators serve the same receiver network as plain JSON, keyed by registration, ICAO hex,
callsign or a point and radius.

Two providers, tried in order: adsb.fi's open-data API, then adsb.lol. Both speak the readsb
`aircraft.json` row format, so one parser covers them. adsb.fi asks for at most one request a
second and adsb.lol rate-limits by IP per day, so a short cache collapses a watch that asks again
inside the same few seconds, and a 429 on one provider falls through to the other instead of
failing the call. Base URLs are pinned from config, never model-supplied; only the identifier or
coordinates go out, with a plain client name (no contact, which would name the owner).

`lookup` returns `(Lookup | None, ok)` like the other pinned clients: `ok` is False only when
every provider failed, so "not transmitting right now" (ok, empty) stays distinct from an outage.
An identifier that one network has not heard is asked of the next, since their feeders differ.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal
from urllib.parse import quote

import httpx
import structlog
from cachetools import TTLCache

log = structlog.get_logger()

_TIMEOUT = 12.0
_UA = "JBrain2 research"
# Long enough to absorb a re-ask inside one turn, short enough that a position is never stale
# by more than a few seconds of flight (~0.5 km at 120 kt).
_CACHE_TTL_S = 8.0
_CACHE_MAX_ENTRIES = 128
# Both providers cap a point query at 250 nautical miles.
MAX_RADIUS_NM = 250.0

Kind = Literal["registration", "hex", "callsign", "point"]

_HEX_RE = re.compile(r"^~?[0-9a-f]{6}$")
_IDENT_RE = re.compile(r"^[A-Z0-9-]{2,10}$")
# Registry fields are free text anyone can submit; one line each, bounded, so a crafted owner
# name cannot fake extra result lines.
_CTRL_RE = re.compile(r"[\s\x00-\x1f\x7f]+")
_MAX_FIELD_CHARS = 80


@dataclass(frozen=True)
class Provider:
    """One aggregator: its name, as the tool cites it, and how it spells each query's path."""

    name: str
    base_url: str
    registration: str
    hex: str
    callsign: str
    point: str  # format fields: lat, lon, dist
    map_url: str  # the provider's own live map for one hex, for the owner to open

    def path(self, kind: Kind, value: str, *, lat: float, lon: float, dist: float) -> str:
        if kind == "point":
            return self.point.format(lat=f"{lat:.5f}", lon=f"{lon:.5f}", dist=f"{dist:g}")
        template = {"registration": self.registration, "hex": self.hex, "callsign": self.callsign}
        return template[kind].format(quote(value, safe=""))


def adsbfi(base_url: str) -> Provider:
    return Provider(
        name="adsb.fi",
        base_url=base_url.rstrip("/"),
        registration="/api/v2/registration/{}",
        hex="/api/v2/hex/{}",
        callsign="/api/v2/callsign/{}",
        point="/api/v3/lat/{lat}/lon/{lon}/dist/{dist}",
        map_url="https://globe.adsb.fi/?icao={}",
    )


def adsblol(base_url: str) -> Provider:
    return Provider(
        name="adsb.lol",
        base_url=base_url.rstrip("/"),
        registration="/v2/reg/{}",
        hex="/v2/hex/{}",
        callsign="/v2/callsign/{}",
        point="/v2/lat/{lat}/lon/{lon}/dist/{dist}",
        map_url="https://adsb.lol/?icao={}",
    )


@dataclass(frozen=True)
class Aircraft:
    """One aircraft as the receiver network last heard it. Every reading is optional: a Mode-S
    only target has no position, an aircraft on the ground reports `alt_baro: "ground"`."""

    hex: str
    registration: str
    callsign: str
    type_code: str
    description: str
    owner: str
    lat: float | None
    lon: float | None
    on_ground: bool
    alt_baro_ft: int | None
    alt_geom_ft: int | None
    ground_speed_kt: float | None
    track_deg: float | None
    vertical_rate_fpm: int | None
    squawk: str
    emergency: str
    position_age_s: float | None
    seen_age_s: float | None
    source: str  # adsb, mlat, tisb, other — how the position was derived


@dataclass(frozen=True)
class Lookup:
    """What one query returned: the aircraft, which provider answered, and the provider's own
    clock (ms since epoch) the ages are measured from."""

    aircraft: tuple[Aircraft, ...]
    provider: str
    now_ms: int | None
    map_url: str


def normalize(kind: Kind, value: str) -> str | None:
    """The identifier as the providers expect it, or None when it cannot be one. Registrations
    and callsigns are upper-cased with spaces dropped; a hex is six hex digits (a leading `~`
    marks a non-ICAO TIS-B address and is kept)."""
    raw = value.strip().replace(" ", "")
    if kind == "hex":
        hex_ = raw.lower()
        return hex_ if _HEX_RE.match(hex_) else None
    ident = raw.upper()
    return ident if _IDENT_RE.match(ident) else None


class AdsbClient:
    """Query the pinned providers in order. `transport` is injectable so tests run against a
    mock with no network; a provider with an empty base URL is skipped, and with none left the
    client reports itself unconfigured."""

    def __init__(
        self,
        providers: list[Provider],
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        cache_ttl_s: float = _CACHE_TTL_S,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._providers = [p for p in providers if p.base_url]
        self._transport = transport
        self._cache: TTLCache[tuple, Lookup] | None = (
            TTLCache(maxsize=_CACHE_MAX_ENTRIES, ttl=cache_ttl_s, timer=clock)
            if cache_ttl_s > 0
            else None
        )

    @property
    def configured(self) -> bool:
        return bool(self._providers)

    async def lookup(
        self,
        kind: Kind,
        value: str = "",
        *,
        lat: float = 0.0,
        lon: float = 0.0,
        radius_nm: float = 0.0,
    ) -> tuple[Lookup | None, bool]:
        """Every aircraft matching the query, from the first provider that answers. Returns
        (lookup, ok); ok=False (lookup None) only when every provider failed."""
        dist = max(1.0, min(radius_nm, MAX_RADIUS_NM))
        key = (kind, value, round(lat, 4), round(lon, 4), dist)
        if self._cache is not None and (cached := self._cache.get(key)) is not None:
            return cached, True
        empty: Lookup | None = None
        async with httpx.AsyncClient(timeout=_TIMEOUT, transport=self._transport) as client:
            for provider in self._providers:
                url = provider.base_url + provider.path(kind, value, lat=lat, lon=lon, dist=dist)
                try:
                    resp = await client.get(
                        url, headers={"Accept": "application/json", "User-Agent": _UA}
                    )
                    resp.raise_for_status()
                    body = resp.json()
                except (httpx.HTTPError, ValueError) as exc:
                    log.warning("web.adsb_failed", provider=provider.name, error=repr(exc))
                    continue
                if not isinstance(body, dict):
                    log.warning("web.adsb_bad_body", provider=provider.name)
                    continue
                result = Lookup(
                    aircraft=tuple(_parse_rows(body)),
                    provider=provider.name,
                    now_ms=_int(body.get("now")),
                    map_url=provider.map_url,
                )
                if not result.aircraft and kind != "point":
                    empty = empty or result
                    continue
                if self._cache is not None:
                    self._cache[key] = result
                return result, True
        if empty is not None:
            if self._cache is not None:
                self._cache[key] = empty
            return empty, True
        return None, False


def _parse_rows(body: dict) -> list[Aircraft]:
    rows = body.get("ac")
    if rows is None:
        rows = body.get("aircraft")
    return [
        a
        for row in (rows if isinstance(rows, list) else [])
        if isinstance(row, dict) and (a := _parse(row)) is not None
    ]


def _parse(row: dict) -> Aircraft | None:
    hex_ = str(row.get("hex") or "").strip().lower()
    if not _HEX_RE.match(hex_):
        return None
    alt = row.get("alt_baro")
    on_ground = alt == "ground"
    rate = row.get("baro_rate", row.get("geom_rate"))
    return Aircraft(
        hex=hex_,
        registration=_str(row.get("r")),
        callsign=_str(row.get("flight")),
        type_code=_str(row.get("t")),
        description=_str(row.get("desc")),
        owner=_str(row.get("ownOp")),
        lat=_float(row.get("lat")),
        lon=_float(row.get("lon")),
        on_ground=on_ground,
        alt_baro_ft=None if on_ground else _int(alt),
        alt_geom_ft=_int(row.get("alt_geom")),
        ground_speed_kt=_float(row.get("gs")),
        track_deg=_float(row.get("track")),
        vertical_rate_fpm=_int(rate),
        squawk=_str(row.get("squawk")),
        emergency=_str(row.get("emergency")),
        position_age_s=_float(row.get("seen_pos")),
        seen_age_s=_float(row.get("seen")),
        source=_source(row),
    )


def _source(row: dict) -> str:
    """How the position was derived. readsb lists the fields that came from MLAT or TIS-B; a
    `type` starting with mlat/tisb says the same for the whole target."""
    kind = str(row.get("type") or "")
    if row.get("mlat") or kind.startswith("mlat"):
        return "mlat"
    if row.get("tisb") or kind.startswith("tisb"):
        return "tisb"
    if kind.startswith("adsb") or kind.startswith("adsr"):
        return "adsb"
    return "other" if kind else ""


def _str(raw: object) -> str:
    if raw is None:
        return ""
    return _CTRL_RE.sub(" ", str(raw)).strip()[:_MAX_FIELD_CHARS]


def _float(raw: object) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        return None
    return float(raw)


def _int(raw: object) -> int | None:
    value = _float(raw)
    return None if value is None else int(round(value))
