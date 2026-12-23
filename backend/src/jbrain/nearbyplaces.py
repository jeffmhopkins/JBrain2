"""Nearby businesses and amenities from OpenStreetMap, for jerv's `nearby_places`.

The owner chose this source on 2026-12-23 ("OpenStreetMap, coarse area only"): the box
asks a public Overpass server for everything of one kind inside a square of whole cells of
a fixed 0.05-degree grid, centred on the fix's own cell, then ranks the answer by distance
on the box. Every position inside one cell sends the identical request for a given radius,
so what leaves the box says only which cell (about 5 km) the owner is in.

A kind the owner names ("gas station", "coffee") maps to OpenStreetMap tags here. Any
other words are searched as a name ("Wawa", "Publix"), within the same square.
"""

import math
import re
from dataclasses import dataclass

import httpx
import structlog

log = structlog.get_logger()

GRID_DEG = 0.05
MAX_RADIUS_M = 15_000.0
DEFAULT_RADIUS_M = 5_000.0
_TIMEOUT = 20.0
_EARTH_M = 6_371_000.0
_M_PER_DEG = 111_320.0
# Overpass caps the work per answer; far more than any ranking here needs.
_MAX_ELEMENTS = 300
_MAX_NAME = 40

# Each kind is a list of `key=value` alternatives (any one matches).
_KINDS: dict[str, tuple[str, ...]] = {
    "gas station": ("amenity=fuel",),
    "ev charger": ("amenity=charging_station",),
    "coffee": ("amenity=cafe",),
    "restaurant": ("amenity=restaurant",),
    "fast food": ("amenity=fast_food",),
    "bar": ("amenity=bar", "amenity=pub"),
    "pharmacy": ("amenity=pharmacy", "healthcare=pharmacy"),
    "hospital": ("amenity=hospital",),
    "urgent care": ("healthcare=urgent_care", "amenity=clinic"),
    "atm": ("amenity=atm",),
    "bank": ("amenity=bank",),
    "grocery store": ("shop=supermarket", "shop=grocery"),
    "convenience store": ("shop=convenience",),
    "hardware store": ("shop=hardware", "shop=doityourself"),
    "hotel": ("tourism=hotel", "tourism=motel"),
    "parking": ("amenity=parking",),
    "car wash": ("amenity=car_wash",),
    "car repair": ("shop=car_repair", "shop=tyres"),
    "post office": ("amenity=post_office",),
    "police": ("amenity=police",),
    "library": ("amenity=library",),
    "park": ("leisure=park",),
    "restroom": ("amenity=toilets",),
    "vet": ("amenity=veterinary",),
    "ice cream": ("amenity=ice_cream",),
    "pizza": ("cuisine=pizza",),
    "liquor store": ("shop=alcohol",),
    "laundromat": ("shop=laundry",),
    "gym": ("leisure=fitness_centre",),
}

_SYNONYMS: dict[str, str] = {
    "gas": "gas station",
    "gas stations": "gas station",
    "fuel": "gas station",
    "petrol": "gas station",
    "charging": "ev charger",
    "charger": "ev charger",
    "ev charging": "ev charger",
    "cafe": "coffee",
    "coffee shop": "coffee",
    "restaurants": "restaurant",
    "food": "restaurant",
    "fast-food": "fast food",
    "pub": "bar",
    "drugstore": "pharmacy",
    "er": "hospital",
    "emergency room": "hospital",
    "clinic": "urgent care",
    "cash": "atm",
    "grocery": "grocery store",
    "groceries": "grocery store",
    "supermarket": "grocery store",
    "convenience": "convenience store",
    "hardware": "hardware store",
    "motel": "hotel",
    "tire shop": "car repair",
    "mechanic": "car repair",
    "toilet": "restroom",
    "bathroom": "restroom",
    "veterinarian": "vet",
    "liquor": "liquor store",
    "laundry": "laundromat",
}


@dataclass(frozen=True)
class Place:
    name: str
    kind: str | None
    latitude: float
    longitude: float
    distance_m: float
    bearing: str
    address: str | None
    opening_hours: str | None


@dataclass(frozen=True)
class SearchArea:
    south: float
    west: float
    north: float
    east: float


def resolve_kind(query: str) -> str | None:
    """The known kind a query names, or None to search it as a name."""
    q = " ".join(query.lower().replace("_", " ").split())
    if q in _KINDS:
        return q
    if q in _SYNONYMS:
        return _SYNONYMS[q]
    for singular in (
        q[:-3] + "y" if q.endswith("ies") else None,
        q[:-1] if q.endswith("s") else None,
    ):
        if singular in _KINDS:
            return singular
        if singular in _SYNONYMS:
            return _SYNONYMS[singular]
    return None


def search_area(lat: float, lon: float, radius_m: float) -> SearchArea:
    """The fix's own grid cell widened by whole cells on every side, enough to cover
    `radius_m` from anywhere inside it. Built from the cell, never the fix, so asking
    with several radii can't be combined to place the owner more finely than the cell."""
    row, col = math.floor(lat / GRID_DEG), math.floor(lon / GRID_DEG)
    cell_lat_m = GRID_DEG * _M_PER_DEG
    # The cell's narrowest edge is at the latitude nearer a pole.
    edge = max(abs(row), abs(row + 1)) * GRID_DEG
    cell_lon_m = cell_lat_m * max(math.cos(math.radians(min(edge, 89.0))), 0.01)
    rows, cols = math.ceil(radius_m / cell_lat_m), math.ceil(radius_m / cell_lon_m)
    return SearchArea(
        south=max(round((row - rows) * GRID_DEG, 6), -90.0),
        west=max(round((col - cols) * GRID_DEG, 6), -180.0),
        north=min(round((row + 1 + rows) * GRID_DEG, 6), 90.0),
        east=min(round((col + 1 + cols) * GRID_DEG, 6), 180.0),
    )


def clean_name(value: str) -> str:
    """A name as it may go into an Overpass regex in double quotes: letters, spaces and
    a few marks, with no digits, so no coordinate can ride a name search. Empty if
    nothing is left."""
    kept = re.sub(r"[^\w '&.-]|\d|_", "", value, flags=re.UNICODE)
    kept = "".join(c for c in kept if not c.isnumeric())
    words = [w for w in kept.split() if any(c.isalpha() for c in w)]
    return " ".join(words)[:_MAX_NAME].strip()


def _pattern(name: str) -> str:
    # The only regex metacharacter `clean_name` keeps; a bracket needs no backslash, which
    # Overpass strings would read as their own escape.
    return clean_name(name).replace(".", "[.]")


def overpass_query(area: SearchArea, kind: str | None, name: str) -> str:
    box = f"({area.south},{area.west},{area.north},{area.east})"
    if kind is not None:
        parts = []
        for tag in _KINDS[kind]:
            key, value = tag.split("=", 1)
            parts.append(f'nwr["{key}"="{value}"]{box};')
        body = "".join(parts)
    else:
        pattern = _pattern(name)
        keys = "^(amenity|shop|tourism|leisure|healthcare)$"
        body = f'nwr["name"~"{pattern}",i][~"{keys}"~"."]{box};'
    return f"[out:json][timeout:15];({body});out center tags {_MAX_ELEMENTS};"


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * _EARTH_M * math.asin(math.sqrt(a))


_COMPASS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")


def bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> str:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    deg = (math.degrees(math.atan2(y, x)) + 360.0) % 360.0
    return _COMPASS[int((deg + 22.5) // 45) % 8]


_MAX_FIELD = 80


def _text(value: str | None) -> str | None:
    """A tag as one short line: anyone can edit OSM, so a name can't add lines of its own."""
    if not value:
        return None
    flat = " ".join(value.split())
    return flat[:_MAX_FIELD] or None


def _address(tags: dict[str, str]) -> str | None:
    street = " ".join(p for p in (tags.get("addr:housenumber"), tags.get("addr:street")) if p)
    parts = [p for p in (street, tags.get("addr:city")) if p]
    return _text(", ".join(parts))


def _kind_label(tags: dict[str, str]) -> str | None:
    for key in ("amenity", "shop", "tourism", "leisure", "healthcare"):
        if key in tags:
            return tags[key].replace("_", " ")
    return None


def rank(
    elements: list[dict], lat: float, lon: float, *, radius_m: float, limit: int
) -> list[Place]:
    """The elements within `radius_m` of the fix, nearest first, unnamed ones labelled
    by their brand or operator so a chain's station still reads as itself."""
    out: list[Place] = []
    for el in elements:
        if not isinstance(el, dict):
            continue
        center = el.get("center") if el.get("type") != "node" else el
        if not isinstance(center, dict):
            continue
        plat, plon = center.get("lat"), center.get("lon")
        if not isinstance(plat, int | float) or not isinstance(plon, int | float):
            continue
        raw_tags = el.get("tags")
        tags = {str(k): str(v) for k, v in (raw_tags if isinstance(raw_tags, dict) else {}).items()}
        d = haversine_m(lat, lon, plat, plon)
        if d > radius_m:
            continue
        name = _text(tags.get("name") or tags.get("brand") or tags.get("operator"))
        out.append(
            Place(
                name=name or "(unnamed)",
                kind=_text(_kind_label(tags)),
                latitude=float(plat),
                longitude=float(plon),
                distance_m=d,
                bearing=bearing(lat, lon, plat, plon),
                address=_address(tags),
                opening_hours=_text(tags.get("opening_hours")),
            )
        )
    out.sort(key=lambda p: p.distance_m)
    # One OSM feature is often mapped twice (a station's node and its forecourt way).
    seen: set[tuple[str, int]] = set()
    unique: list[Place] = []
    for p in out:
        key = (p.name.lower(), round(p.distance_m / 60))
        if key in seen:
            continue
        seen.add(key)
        unique.append(p)
    return unique[:limit]


class OverpassClient:
    """POSTs one query to the configured Overpass interpreter. Empty URL: never calls."""

    def __init__(self, url: str, transport: httpx.AsyncBaseTransport | None = None):
        self._url = url
        self._transport = transport

    @property
    def enabled(self) -> bool:
        return bool(self._url)

    async def elements(self, query: str) -> list[dict] | None:
        """The answer's elements, or None on any failure (the caller says so)."""
        if not self._url:
            return None
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT, transport=self._transport) as client:
                resp = await client.post(
                    self._url,
                    data={"data": query},
                    headers={"User-Agent": "jbrain-nearby/1"},
                )
                resp.raise_for_status()
                data = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("nearby.overpass_failed", error=repr(exc))
            return None
        elements = data.get("elements") if isinstance(data, dict) else None
        return elements if isinstance(elements, list) else None
