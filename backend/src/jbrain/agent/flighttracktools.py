"""jerv's `flight_track` tool: where an aircraft is right now, from the free ADS-B networks.

The live map sites draw their positions with WebGL, which neither web_fetch nor a fenced browser
reliably reads, so a "where is N6747H" turn used to end with the owner told to open an app
(2026-12-26). This asks the community aggregators (`web/adsb.py`) directly: by registration,
ICAO hex or callsign, or for everything within a radius of a point. When a lookup by identifier
also carries a point, each aircraft gets its distance and bearing from it, which is the question
behind "is it near the launch pad".

`web`-gated like web_search: a pinned public source, and only the identifier or the coordinates
leave the box. Each aircraft surfaces its provider's live-map page as a citation chip.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from urllib.parse import quote

from jbrain.agent.brainevents import BrainEmit
from jbrain.agent.contracts import WebSource
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.web.adsb import MAX_RADIUS_NM, AdsbClient, Aircraft, Kind, Lookup, normalize

_DEFAULT_RADIUS_NM = 25.0
_DEFAULT_LIMIT = 25
_MAX_LIMIT = 100
# A position older than this is the last place it was heard, not where it is.
_STALE_S = 60.0
_EARTH_NM = 3440.065
_COMPASS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
_SPECIAL_SQUAWKS = {"7500": "hijack", "7600": "radio failure", "7700": "emergency"}
_SOURCE_LABEL = {"adsb": "ADS-B", "mlat": "MLAT", "tisb": "TIS-B", "other": "Mode S"}
_ABOUT = "free community ADS-B receiver network"


def _deg(deg: float) -> str:
    """Whole degrees, 000-359: 359.6 rounds to 000, never 360."""
    return f"{round(deg) % 360:03d}°"


def _compass(deg: float) -> str:
    return _COMPASS[int(((deg % 360) + 22.5) // 45) % 8]


def _distance_bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> tuple[float, float]:
    """Great-circle distance in nautical miles and the initial bearing from point 1 to 2."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlon = math.radians(lon2 - lon1)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlon / 2) ** 2
    dist = 2 * _EARTH_NM * math.asin(math.sqrt(min(1.0, a)))
    y = math.sin(dlon) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dlon)
    return dist, (math.degrees(math.atan2(y, x)) + 360) % 360


def _age(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.1f} s"
    if seconds < 3600:
        return f"{seconds / 60:.0f} min"
    return f"{seconds / 3600:.1f} h"


def _name(ac: Aircraft) -> str:
    ident = ac.registration or ac.callsign or ac.hex
    kind = ", ".join(x for x in (ac.description, ac.type_code) if x)
    head = f"{ident} ({kind})" if kind else ident
    extras = [ac.owner] if ac.owner else []
    if ac.callsign and ac.callsign != ac.registration:
        extras.append(f"callsign {ac.callsign}")
    extras.append(f"hex {ac.hex}")
    return " · ".join([head, *extras])


def _readings(ac: Aircraft) -> str:
    parts: list[str] = []
    if ac.lat is not None and ac.lon is not None:
        parts.append(f"at {ac.lat:.5f}, {ac.lon:.5f}")
    else:
        parts.append("no position (heard, but not locating itself)")
    if ac.on_ground:
        parts.append("ON THE GROUND")
    elif ac.alt_baro_ft is not None:
        parts.append(f"{ac.alt_baro_ft:,} ft (pressure altitude)")
    elif ac.alt_geom_ft is not None:
        parts.append(f"{ac.alt_geom_ft:,} ft (GPS altitude)")
    if ac.ground_speed_kt is not None:
        parts.append(f"{ac.ground_speed_kt:.0f} kt")
    if ac.track_deg is not None:
        parts.append(f"track {_deg(ac.track_deg)} ({_compass(ac.track_deg)})")
    if ac.vertical_rate_fpm is not None and not ac.on_ground:
        rate = ac.vertical_rate_fpm
        if abs(rate) < 200:
            parts.append("level")
        else:
            parts.append(f"{'climbing' if rate > 0 else 'descending'} {abs(rate):,} ft/min")
    if ac.squawk:
        special = _SPECIAL_SQUAWKS.get(ac.squawk)
        parts.append(f"squawk {ac.squawk}" + (f" ({special.upper()})" if special else ""))
    if ac.emergency and ac.emergency != "none":
        parts.append(f"EMERGENCY: {ac.emergency}")
    return " · ".join(parts)


def _freshness(ac: Aircraft) -> str:
    age = ac.position_age_s if ac.lat is not None else ac.seen_age_s
    label = _SOURCE_LABEL.get(ac.source, "")
    via = f" via {label}" if label else ""
    if age is None:
        return f"heard{via}, age unknown"
    if age > _STALE_S:
        return f"LAST heard {_age(age)} ago{via}: not a live position"
    return f"position {_age(age)} old{via}"


def _format(ac: Aircraft, ref: tuple[float, float] | None) -> str:
    lines = [f"- {_name(ac)}", f"  {_readings(ac)}", f"  {_freshness(ac)}"]
    if ref is not None and ac.lat is not None and ac.lon is not None:
        dist, bearing = _distance_bearing(ref[0], ref[1], ac.lat, ac.lon)
        lines.append(
            f"  {dist:.1f} nm ({dist * 1.15078:.1f} mi) from {ref[0]:.4f}, {ref[1]:.4f},"
            f" bearing {_deg(bearing)} ({_compass(bearing)}) from there"
        )
    return "\n".join(lines)


def _brief(aircraft: list[Aircraft], ref: tuple[float, float] | None) -> str:
    """The step row's answer: one aircraft's state and range, or how many were listed."""
    if len(aircraft) > 1:
        return f"{len(aircraft)} aircraft"
    ac = aircraft[0]
    parts = [ac.registration or ac.callsign or ac.hex]
    if ac.on_ground:
        parts.append("on the ground")
    elif ac.alt_baro_ft is not None:
        parts.append(f"{ac.alt_baro_ft:,} ft")
    if ref is not None and ac.lat is not None and ac.lon is not None:
        parts.append(f"{_distance_bearing(ref[0], ref[1], ac.lat, ac.lon)[0]:.0f} nm away")
    return " · ".join(parts)


def _as_of(lookup: Lookup) -> str:
    if lookup.now_ms is None:
        return ""
    stamp = datetime.fromtimestamp(lookup.now_ms / 1000, tz=UTC)
    return f", as of {stamp:%H:%M:%S} UTC"


def _real(raw: object) -> float | None:
    """A JSON number, never a string: the position guard scans the arguments as the model wrote
    them, so a string like "3.4632e1" would pass it and then convert to the owner's latitude.
    What the guard saw must be what goes out."""
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        return None
    try:
        value = float(raw)
    except OverflowError:
        return None
    return value if math.isfinite(value) else None


def _coord(raw: object, bound: float) -> float | None:
    value = _real(raw)
    return value if value is not None and -bound <= value <= bound else None


def _number(raw: object, default: float, low: float, high: float) -> float:
    value = _real(raw)
    return default if value is None else max(low, min(value, high))


def _query(arguments: dict) -> tuple[Kind, str] | str | None:
    """Which identifier the call names, normalized; None when it names none (a point search);
    or the refusal text. One at a time: the providers answer one question per request, and a
    mixed call means the model is unsure which it has."""
    named = [
        (kind, str(arguments.get(field) or "").strip())
        for kind, field in (
            ("registration", "registration"),
            ("hex", "hex"),
            ("callsign", "callsign"),
        )
        if str(arguments.get(field) or "").strip()
    ]
    if len(named) > 1:
        return "flight_track takes ONE of registration, hex or callsign per call."
    if not named:
        return None
    kind, raw = named[0]
    value = normalize(kind, raw)  # type: ignore[arg-type]
    if value is None:
        shape = (
            "six hex digits, e.g. a8ede9" if kind == "hex" else "letters and digits, e.g. N6747H"
        )
        return f"flight_track: {raw!r} is not a {kind} ({shape})."
    return kind, value  # type: ignore[return-value]


def build_flight_track_handlers(
    client: AdsbClient, emit: BrainEmit | None = None
) -> dict[str, ToolHandler]:
    """`emit(kind, text)`, if given, fires the wall display's web tendril for the reach."""

    async def flight_track(arguments: dict, ctx: ToolContext) -> str:
        if not client.configured:
            return "Live flight tracking is not configured on this instance."
        query = _query(arguments)
        if isinstance(query, str):
            return query
        lat = _coord(arguments.get("lat"), 90.0)
        lon = _coord(arguments.get("lon"), 180.0)
        has_point = lat is not None and lon is not None
        if (arguments.get("lat") is not None or arguments.get("lon") is not None) and not has_point:
            return "flight_track: lat and lon must both be given, as decimal degrees."
        limit = int(_number(arguments.get("limit"), _DEFAULT_LIMIT, 1, _MAX_LIMIT))

        if query is None:
            if not has_point:
                return (
                    "flight_track needs a registration (tail number), hex or callsign, or a lat"
                    " and lon to list what is flying near that point."
                )
            assert lat is not None and lon is not None
            radius = _number(arguments.get("radius_nm"), _DEFAULT_RADIUS_NM, 1, MAX_RADIUS_NM)
            what = f"within {radius:g} nm of {lat:.4f}, {lon:.4f}"
            if emit:
                emit("web_search", f"aircraft {what}")
            lookup, ok = await client.lookup("point", lat=lat, lon=lon, radius_nm=radius)
        else:
            kind, value = query
            what = f"{kind} {value}"
            if emit:
                emit("web_search", f"aircraft {value}")
            lookup, ok = await client.lookup(kind, value)

        if not ok or lookup is None:
            return ToolOutput(
                "The live ADS-B feeds are unreachable right now (every provider failed or rate"
                " limited the call). Try again in a minute; do not report a position.",
                result_brief="feeds unreachable",
            )
        header = f"Source: {lookup.provider} ({_ABOUT}){_as_of(lookup)}."
        if not lookup.aircraft:
            return ToolOutput(
                f"{header}\nNothing matching {what} is transmitting right now (no network"
                " checked has heard it). For one aircraft"
                " that usually means it is on the ground with the transponder off, or flying"
                " low outside receiver coverage. It is not evidence it was never there, and it"
                " says nothing about where it was earlier.",
                result_brief="not transmitting",
            )
        ref = (lat, lon) if lat is not None and lon is not None else None
        aircraft = list(lookup.aircraft)
        if ref is not None:
            aircraft.sort(
                key=lambda a: (
                    _distance_bearing(ref[0], ref[1], a.lat, a.lon)[0]
                    if a.lat is not None and a.lon is not None
                    else math.inf
                )
            )
        shown = aircraft[:limit]
        more = len(aircraft) - len(shown)
        body = "\n".join(_format(a, ref) for a in shown)
        tail = f"\n(+{more} more not shown; raise limit or narrow the radius.)" if more else ""
        text = (
            f"{header}\n{len(aircraft)} aircraft {what}:\n{body}{tail}\n\n"
            "This is a live position, not history: quote the time with it, and run the tool"
            " again rather than reuse it. Pressure altitude is not height above the ground."
        )
        sources = tuple(
            WebSource(
                url=lookup.map_url.format(quote(a.hex, safe="~")),
                title=f"{a.registration or a.callsign or a.hex} on {lookup.provider}",
            )
            for a in shown[:5]
        )
        return ToolOutput(text, web_sources=sources, result_brief=_brief(aircraft, ref))

    return {"flight_track": flight_track}
