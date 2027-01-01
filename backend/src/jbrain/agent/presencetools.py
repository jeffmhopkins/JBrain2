"""jerv's owner-location tool: `current_location` (docs/reference/ASSISTANT.md "Agent selection").

jerv answers location from the position the PWA captured for THIS turn (the same warm
geolocation fix note sends attach) — or, when this turn carried none, the owner's
cached last-known warm fix (`ToolContext.here_as_of` marks it, and the answer says so).
It does NOT read the owner's location domain: no saved places, no OwnTracks device
history.

Resolution is low-footprint by default and the caller picks the detail (`detail`):
- `"city"` (default) — an in-process offline reverse-geocode (`CityGeocoder`, the
  bundled GeoNames cities) names the NEAREST city/region/country: no service, no
  index, no egress;
- `"address"` — when the owner wants a SPECIFIC street address and they configured an
  external geocoder, a direct reverse lookup returns the street (jerv's direct-egress
  sandbox — only the coordinate leaves the box), falling back to the city otherwise;
- `"coordinates"` — the raw latitude/longitude of the fix, reported verbatim with no
  geocoding (also the fallback when no populated place is near enough).

A cached fix is always reported as last-known with its age — never as "here now".

It is gated to jerv alone — a `web`-class (opt-in) tool the default knowledge agent
is never offered (see contracts.PermissionClass).
"""

import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlencode

import structlog

from jbrain.agent.contracts import ViewPayload
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.citygeocode import CityGeocoder
from jbrain.geocode import AddressHit, NominatimReverseClient, NominatimSearchClient
from jbrain.nearbyplaces import (
    DEFAULT_RADIUS_M,
    MAX_RADIUS_M,
    OverpassClient,
    Place,
    bearing,
    clean_name,
    haversine_m,
    overpass_query,
    rank,
    resolve_kind,
    search_area,
)

log = structlog.get_logger()

_NO_FIX = (
    "I don't have the owner's current location for this turn. They can share it from"
    " the app (location capture), and then I can help with where they are or nearby info."
)
_STALE_TAIL = " — they may have moved since"


def _ago(age_seconds: float) -> str:
    """A coarse human "how long ago" (minutes under 90, else hours), mirroring
    `locations.presence._ago` — a freshness cue, never a precise timestamp."""
    mins = round(age_seconds / 60)
    if mins < 1:
        return "just now"
    if mins < 90:
        return f"{mins} min ago"
    return f"{round(age_seconds / 3600)} h ago"


def _staleness(as_of: datetime | None) -> str | None:
    """The "N ago" cue for a cached fix, or None when `here` is this turn's live fix."""
    if as_of is None:
        return None
    return _ago((datetime.now(UTC) - as_of).total_seconds())


def _city_phrase(hit, ago: str | None) -> str:  # noqa: ANN001 - CityHit, loose to avoid an import cycle
    where = ", ".join(p for p in (hit.name, hit.region, hit.country) if p)
    km = hit.distance_m / 1000.0
    place = f"in {where}" if km < 1.0 else f"near {where} (about {round(km)} km away)"
    if ago is None:
        return f"The owner is {place}."
    return (
        f"The owner has no live fix this turn; their last known location ({ago})"
        f" was {place}{_STALE_TAIL}."
    )


def _coords_phrase(lat: float, lon: float, ago: str | None) -> str:
    if ago is None:
        return f"The owner's current coordinates are {lat:.5f}, {lon:.5f}."
    return (
        f"The owner has no live fix this turn; their last known coordinates ({ago})"
        f" were {lat:.5f}, {lon:.5f}{_STALE_TAIL}."
    )


def _address_phrase(addr: str, ago: str | None) -> str:
    if ago is None:
        return f"The owner is at {addr}."
    return (
        f"The owner has no live fix this turn; their last known address ({ago})"
        f" was {addr}{_STALE_TAIL}."
    )


def _brief(text: str, limit: int = 32) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "\u2026"


_DEFAULT_LIMIT = 5
_MAX_LIMIT = 10


def _distance(m: float) -> str:
    miles = m / 1609.344
    return f"{miles:.1f} mi ({m / 1000:.1f} km)"


def _place_line(i: int, p: Place) -> str:
    kind = f" ({p.kind})" if p.kind else ""
    bits = [f"{i}. {p.name}{kind}: {_distance(p.distance_m)} {p.bearing}"]
    if p.address:
        bits.append(p.address)
    if p.opening_hours:
        bits.append(f"hours {p.opening_hours}")
    bits.append(
        "directions https://www.google.com/maps/dir/?api=1&destination="
        f"{p.latitude:.6f},{p.longitude:.6f}"
    )
    return " · ".join(bits)


NAV_VIEW = "navigation_card"
_NAV_MODES = ("driving", "walking", "bicycling", "transit")
# How far around the owner an address search prefers its hits. Only the grid-snapped square
# is sent, and Nominatim still answers from outside it, so a trip across the state works.
_NAV_BIAS_M = 50_000.0


@dataclass(frozen=True)
class _Destination:
    name: str
    address: str | None
    latitude: float
    longitude: float
    # What Google Maps is asked to route to: a place's own point, or an address as text so
    # Google's geocoder, not OSM's, finds the door.
    target: str


def directions_url(target: str, mode: str) -> str:
    # `dir_action=navigate` starts turn-by-turn at once, not the route preview (Google Maps
    # URLs, "Directions" action).
    query = urlencode(
        {"api": "1", "destination": target, "travelmode": mode, "dir_action": "navigate"}
    )
    return f"https://www.google.com/maps/dir/?{query}"


def _from_place(p: Place) -> _Destination:
    return _Destination(
        name=p.name,
        address=p.address,
        latitude=p.latitude,
        longitude=p.longitude,
        target=f"{p.latitude:.6f},{p.longitude:.6f}",
    )


_HOUSE_NUMBER = re.compile(r"^\d+[a-z]?\s+\w", re.IGNORECASE)
_STREET_WORD = re.compile(
    r"\b(?:street|st|avenue|ave|road|rd|boulevard|blvd|drive|dr|lane|ln|way|court|ct|"
    r"highway|hwy|parkway|pkwy|place|pl|circle|cir|terrace|trail)\.?$",
    re.IGNORECASE,
)


def _is_address(words: str) -> bool:
    """A house number up front, or a street word at the end. A digit elsewhere is a name
    ("7-Eleven", "Route 66 Diner"), which the nearest-branch search should get; a bare
    street name must not, or "Elm Street" matches the Elm Street Cafe."""
    return bool(_HOUSE_NUMBER.match(words) or _STREET_WORD.search(words))


def _from_address(words: str, hit: AddressHit) -> _Destination:
    # A house number OSM lacks still matters: send the owner's words plus the town that
    # told this street from the others, and let Google find the number on it.
    has_number = bool(_HOUSE_NUMBER.match(words))
    target = f"{words}, {hit.locality}" if has_number and hit.locality else hit.label
    return _Destination(
        name=hit.label.split(",")[0] if not has_number else words,
        address=hit.label,
        latitude=hit.latitude,
        longitude=hit.longitude,
        target=target,
    )


_NEAREST_WORDS = re.compile(r"^(?:the |a |an )?(?:nearest |closest )?", re.IGNORECASE)
_NEAR_ME = re.compile(r" (?:near me|nearby|close by|around here)$", re.IGNORECASE)


def _bare(words: str) -> str:
    """ "the nearest pharmacy near me" → "pharmacy": the search is nearest-first anyway, and
    the extra words would make a kind read as a business name."""
    return _NEAR_ME.sub("", _NEAREST_WORDS.sub("", words)).strip() or words


def _nearest_hit(hits: list[AddressHit], here: tuple[float, float] | None) -> AddressHit:
    if here is None:
        return hits[0]
    return min(hits, key=lambda h: haversine_m(here[0], here[1], h.latitude, h.longitude))


def _clamp(value: object, default: float, low: float, high: float) -> float:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return default if math.isnan(number) else min(max(number, low), high)


def build_presence_handlers(
    city_geocoder: CityGeocoder,
    external_reverse: NominatimReverseClient | None = None,
    overpass: OverpassClient | None = None,
    forward: NominatimSearchClient | None = None,
) -> dict[str, ToolHandler]:
    async def current_location_tool(arguments: dict, ctx: ToolContext) -> str:
        if ctx.here is None:
            if ctx.location_note:
                return ToolOutput(ctx.location_note, result_brief="location off")
            return ToolOutput(_NO_FIX, result_brief="no fix")
        lat, lon = ctx.here
        ago = _staleness(ctx.here_as_of)
        detail = str(arguments.get("detail") or "city").lower()
        # Raw coordinates when explicitly asked — no geocoding, the fix is the answer.
        if detail == "coordinates":
            return ToolOutput(_coords_phrase(lat, lon, ago), result_brief=f"{lat:.3f}, {lon:.3f}")
        # A specific street address only when asked AND an external geocoder is set. An outage
        # of the external reverse-geocoder must fall through to the offline city path below, not
        # raise into the loop — the coarse city is the graceful answer to "where am I".
        if detail == "address" and external_reverse is not None:
            try:
                addr = await external_reverse.reverse(lat, lon)
            except Exception as exc:  # noqa: BLE001 - reverse-geocode outage → offline fallback
                log.warning("agent.current_location_reverse_failed", error=repr(exc))
                addr = None
            if addr:
                return ToolOutput(_address_phrase(addr, ago), result_brief=_brief(str(addr)))
        # Default: name the nearest city offline — no service, no egress.
        try:
            hit = city_geocoder.nearest(lat, lon)
        except Exception as exc:  # noqa: BLE001 - a geocode hiccup is recoverable
            log.warning("agent.current_location_city_failed", error=repr(exc))
            hit = None
        if hit is not None:
            # The place itself, not the sentence about it: a row reading "The owner is in…"
            # spends its width on words the label already said.
            where = ", ".join(p for p in (hit.name, hit.region) if p)
            return ToolOutput(_city_phrase(hit, ago), result_brief=_brief(where))
        # No populated place close enough — the coordinate is the answer.
        return ToolOutput(_coords_phrase(lat, lon, ago), result_brief=f"{lat:.3f}, {lon:.3f}")

    async def nearby_places_tool(arguments: dict, ctx: ToolContext) -> str:
        if ctx.location_note:
            return ToolOutput(ctx.location_note, result_brief="location off")
        if ctx.here is None:
            return ToolOutput(_NO_FIX, result_brief="no fix")
        if overpass is None or not overpass.enabled:
            return ToolOutput("Nearby place search is turned off on this box.", result_brief="off")
        query = " ".join(str(arguments.get("what") or "").split())
        if not query:
            return ToolOutput(
                'Say what to look for, such as "gas station".', result_brief="no query"
            )
        lat, lon = ctx.here
        radius = _clamp(arguments.get("radius_m"), DEFAULT_RADIUS_M, 200.0, MAX_RADIUS_M)
        limit = int(_clamp(arguments.get("limit"), _DEFAULT_LIMIT, 1, _MAX_LIMIT))
        kind = resolve_kind(query)
        if kind is None and not clean_name(query):
            return ToolOutput(
                'Say what to look for as words, a kind such as "gas station" or a business'
                " name, never coordinates.",
                result_brief="no usable query",
            )
        elements = await overpass.elements(
            overpass_query(search_area(lat, lon, radius), kind, query)
        )
        if elements is None:
            return ToolOutput(
                "The map search didn't answer just now. Try again in a minute; don't"
                " browse map sites for this.",
                result_brief="map search failed",
            )
        places = rank(elements, lat, lon, radius_m=radius, limit=limit)
        ago = _staleness(ctx.here_as_of)
        origin = (
            "the owner's position" if ago is None else f"the owner's last known position ({ago})"
        )
        label = kind or f'"{query}"'
        if not places:
            return ToolOutput(
                f"No {label} found within {_distance(radius)} of {origin} on OpenStreetMap."
                " Offer a wider radius.",
                result_brief=f"none within {radius / 1000:.0f} km",
            )
        head = f"Nearest {label} to {origin}, by straight-line distance (OpenStreetMap):"
        lines = [_place_line(i, p) for i, p in enumerate(places, 1)]
        return ToolOutput(
            "\n".join([head, *lines]),
            result_brief=_brief(f"{places[0].name}, {places[0].distance_m / 1609.344:.1f} mi"),
        )

    async def navigate_tool(arguments: dict, ctx: ToolContext) -> str:
        words = _bare(" ".join(str(arguments.get("to") or "").split()))
        if not words:
            return ToolOutput(
                'Say where to go: an address, a place, or a kind such as "pharmacy".',
                result_brief="no destination",
            )
        mode = str(arguments.get("travel_mode") or "driving").lower()
        if mode not in _NAV_MODES:
            mode = "driving"
        show = arguments.get("show") is not False
        # With the chat's Location switch off, the fix is not ours to rank by.
        here = None if ctx.location_note else ctx.here
        address = _is_address(words)
        kind = None if address else resolve_kind(words)
        if kind is not None and here is None:
            note = ctx.location_note or _NO_FIX
            return ToolOutput(note, result_brief="location off" if ctx.location_note else "no fix")
        dest: _Destination | None = None
        lookup_failed = False
        # A kind or a business name is an OSM place near the owner; an address (it has a
        # number) or anything OSM has no such place for goes to the address search.
        searchable = kind is not None or bool(clean_name(words))
        osm = overpass if overpass is not None and overpass.enabled else None
        if kind is not None and osm is None:
            return ToolOutput("Nearby place search is turned off on this box.", result_brief="off")
        if not address and here is not None and osm is not None and searchable:
            elements = await osm.elements(
                overpass_query(search_area(here[0], here[1], MAX_RADIUS_M), kind, words)
            )
            lookup_failed = elements is None
            places = rank(elements or [], here[0], here[1], radius_m=MAX_RADIUS_M, limit=1)
            if places:
                dest = _from_place(places[0])
        if dest is None and kind is None and forward is not None and forward.enabled:
            hits: list[AddressHit] | None = None
            if here is not None:
                area = search_area(here[0], here[1], _NAV_BIAS_M)
                box = (area.west, area.south, area.east, area.north)
                # Inside the square first: a common address's local copy may not make
                # Nominatim's top ten for the whole country.
                hits = await forward.search(words, box, bounded=True)
                lookup_failed = lookup_failed or hits is None
                if not hits:
                    hits = await forward.search(words, box)
            else:
                hits = await forward.search(words)
            lookup_failed = lookup_failed or hits is None
            if hits:
                dest = _from_address(words, _nearest_hit(hits, here))
        if dest is None:
            if lookup_failed:
                return ToolOutput(
                    "The map lookup didn't answer just now. Try again in a minute; don't browse"
                    " map sites for this.",
                    result_brief="lookup failed",
                )
            where = f"within {_distance(MAX_RADIUS_M)} of the owner" if kind else "on the map"
            return ToolOutput(
                f"No {kind or repr(words)} found {where}. Ask the owner for the town or a"
                " nearby landmark.",
                result_brief="not found",
            )
        url = directions_url(dest.target, mode)
        place = (
            dest.name
            if not dest.address or dest.address == dest.name
            else (f"{dest.name} ({dest.address})")
        )
        far = ""
        distance_m: float | None = None
        heading: str | None = None
        if here is not None:
            distance_m = haversine_m(here[0], here[1], dest.latitude, dest.longitude)
            heading = bearing(here[0], here[1], dest.latitude, dest.longitude)
            ago = _staleness(ctx.here_as_of)
            origin = "the owner" if ago is None else f"the owner's last known position ({ago})"
            far = f", {_distance(distance_m)} {heading} of {origin} in a straight line"
        picked = (
            "the nearest match" if here is not None else "the top match (no location to rank by)"
        )
        brief = _brief(dest.name)
        if not show:
            return ToolOutput(
                f"Found {place}{far}, {picked}. Google Maps directions (not opened): {url}",
                result_brief=brief,
            )
        view = ViewPayload(
            view=NAV_VIEW,
            data={
                "name": dest.name,
                "address": dest.address or "",
                "distance_m": round(distance_m) if distance_m is not None else None,
                "bearing": heading or "",
                "mode": mode,
                "url": url,
                "issued_at": datetime.now(UTC).isoformat(),
            },
        )
        return ToolOutput(
            f"Navigating to {place}{far}, {picked}. The owner's app opens Google Maps"
            " turn-by-turn directions by itself, and the card has a Start button too. Say in"
            " one short line where you're sending them; don't ask which one or list others.",
            view=view,
            result_brief=brief,
        )

    return {
        "current_location": current_location_tool,
        "nearby_places": nearby_places_tool,
        "navigate": navigate_tool,
    }
