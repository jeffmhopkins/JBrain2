"""The external geocoder clients: reverse (Phase 7 Wave 4b) and forward, for `navigate`.

On-box reverse geocoding is the offline nearest-city lookup (`jbrain.citygeocode`);
there is no resident geocoder service. The only off-box REVERSE path is the
owner-configured external reverse-geocoder, reached two ways: the staged
`geocode_external` connector (the curator's #9-chokepoint egress) and the direct
`NominatimReverseClient` below (jerv's "specific street address" fallback, inside its
direct-egress sandbox). Both are default OFF — empty `external_geocoder_url`.

A Nominatim-compatible `/reverse` (jsonv2 → `display_name`) is the target; a
Photon-style GeoJSON response is also understood, so `format_address` is shared with
the connector's parser.

The forward lookup (`NominatimSearchClient`) is separate and on by default, like the
Overpass search beside it: it turns an address the owner asked to be taken to into a
point, and sends no more of the owner's position than `nearby_places` does.
"""

from dataclasses import dataclass
from typing import Any

import httpx
import structlog

log = structlog.get_logger()

_TIMEOUT = 10.0
_SEARCH_LIMIT = 10
# A search hit's label goes on a card and into the model's text; anyone can edit OSM.
_MAX_LABEL = 120


def format_address(props: dict[str, Any]) -> str:
    """A geocoder feature's `properties` flattened to one address line (GeoJSON keys:
    name, housenumber, street, city, district, state, postcode, country). We keep the
    populated parts in postal-ish order and drop the rest — empty in, empty out, so the
    caller can treat "" as no usable address."""
    house_street = " ".join(p for p in (props.get("housenumber"), props.get("street")) if p)
    parts = [
        props.get("name"),
        house_street or None,
        props.get("city") or props.get("district"),
        props.get("state"),
        props.get("postcode"),
        props.get("country"),
    ]
    # De-duplicate adjacent repeats (a feed often echoes name == street) and drop blanks.
    out: list[str] = []
    for part in parts:
        if part and (not out or out[-1] != part):
            out.append(str(part))
    return ", ".join(out)


class NominatimReverseClient:
    """A DIRECT reverse-geocode against the owner-configured external geocoder — the
    "specific street address" fallback for jerv's current_location. Unlike the staged
    `geocode_external` connector (the curator's #9-chokepoint egress), this runs
    directly, inside jerv's existing direct-egress sandbox: the only thing that leaves
    the box is the coordinate the owner shared this turn, to the URL the owner set.
    Default OFF — an empty `base_url` yields a client that never calls out.

    Targets a Nominatim-compatible `/reverse` (jsonv2 → `display_name`); a Photon-style
    GeoJSON response is also understood, mirroring the connector's parser."""

    def __init__(self, base_url: str, transport: httpx.AsyncBaseTransport | None = None):
        self._base_url = base_url
        self._transport = transport

    @property
    def enabled(self) -> bool:
        return bool(self._base_url)

    async def reverse(self, latitude: float, longitude: float) -> str | None:
        """The street address for a coordinate, or None (unconfigured, no hit, or an
        outage) — a recoverable miss the caller degrades past, never a raised error."""
        if not self._base_url:
            return None
        try:
            async with httpx.AsyncClient(
                base_url=self._base_url, timeout=_TIMEOUT, transport=self._transport
            ) as client:
                resp = await client.get(
                    "/reverse", params={"format": "jsonv2", "lat": latitude, "lon": longitude}
                )
                resp.raise_for_status()
                data = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("geocode.external_reverse_failed", error=repr(exc))
            return None
        if isinstance(data, dict):
            name = data.get("display_name")
            if isinstance(name, str) and name.strip():
                return name.strip()
            features = data.get("features")
            if isinstance(features, list) and features:
                return format_address((features[0] or {}).get("properties") or {}) or None
        return None


@dataclass(frozen=True)
class AddressHit:
    label: str
    latitude: float
    longitude: float
    # "Town, State ZIP": what tells one same-named street from another, kept apart so a
    # house number Nominatim lacks can be sent on with the owner's own words.
    locality: str


def _locality(addr: dict[str, Any]) -> str:
    town = addr.get("city") or addr.get("town") or addr.get("village") or addr.get("hamlet")
    state_zip = " ".join(p for p in (addr.get("state"), addr.get("postcode")) if p)
    return ", ".join(str(p) for p in (town, state_zip) if p)[:_MAX_LABEL]


def _search_label(hit: dict[str, Any]) -> str:
    """One address line for a search hit, short enough to read on a card: the street
    address and town when Nominatim broke it out, else its long `display_name`."""
    addr = hit.get("address")
    if isinstance(addr, dict):
        street = " ".join(p for p in (addr.get("house_number"), addr.get("road")) if p)
        town = _locality(addr)
        head = hit.get("name") if hit.get("name") and hit.get("name") != addr.get("road") else None
        if street and town:
            return " ".join(", ".join(str(p) for p in (head, street, town) if p).split())[
                :_MAX_LABEL
            ]
    name = hit.get("display_name")
    return " ".join(str(name).split())[:_MAX_LABEL] if name else ""


class NominatimSearchClient:
    """A forward lookup of an address or a named place against a Nominatim `/search`, for
    jerv's `navigate`. What leaves the box is the words the owner asked to go to and, when
    a fix is known, a search square snapped to the same 0.05-degree grid `nearby_places`
    uses (owner, 2026-12-23: "OpenStreetMap, coarse area only"): Nominatim prefers hits
    inside it without being limited to them, and the box picks the nearest itself. Empty
    `base_url` never calls out."""

    def __init__(self, base_url: str, transport: httpx.AsyncBaseTransport | None = None):
        self._base_url = base_url
        self._transport = transport

    @property
    def enabled(self) -> bool:
        return bool(self._base_url)

    async def search(
        self,
        query: str,
        viewbox: tuple[float, float, float, float] | None = None,
        *,
        bounded: bool = False,
    ) -> list[AddressHit] | None:
        """Every hit Nominatim gives (up to its top 10), or None on an outage. `viewbox` is
        (west, south, east, north); `bounded` keeps the hits inside it, else it only ranks."""
        if not self._base_url:
            return None
        params: dict[str, str | int] = {
            "q": query,
            "format": "jsonv2",
            "addressdetails": 1,
            "limit": _SEARCH_LIMIT,
        }
        if viewbox is not None:
            params["viewbox"] = ",".join(f"{v:.6f}" for v in viewbox)
            params["bounded"] = 1 if bounded else 0
        try:
            async with httpx.AsyncClient(
                base_url=self._base_url, timeout=_TIMEOUT, transport=self._transport
            ) as client:
                # Nominatim's usage policy asks every client to name itself.
                resp = await client.get(
                    "/search", params=params, headers={"User-Agent": "jbrain-navigate/1"}
                )
                resp.raise_for_status()
                data = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("geocode.search_failed", error=repr(exc))
            return None
        out: list[AddressHit] = []
        for hit in data if isinstance(data, list) else []:
            if not isinstance(hit, dict):
                continue
            try:
                lat, lon = float(hit["lat"]), float(hit["lon"])
            except (KeyError, TypeError, ValueError):
                continue
            label = _search_label(hit)
            addr = hit.get("address")
            locality = " ".join(_locality(addr).split()) if isinstance(addr, dict) else ""
            if label:
                out.append(AddressHit(label, lat, lon, locality))
        return out
