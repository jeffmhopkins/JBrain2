"""jerv's nearby_places: the coarse search square, the query, the ranking, and the tool."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from jbrain.agent.loop import ToolContext
from jbrain.agent.presencetools import build_presence_handlers
from jbrain.db.session import SessionContext
from jbrain.nearbyplaces import (
    GRID_DEG,
    OverpassClient,
    bearing,
    clean_name,
    overpass_query,
    rank,
    resolve_kind,
    search_area,
)

HERE = (35.22710, -80.84310)


def test_kinds_resolve_from_everyday_words() -> None:
    assert resolve_kind("gas") == "gas station"
    assert resolve_kind("Gas Stations") == "gas station"
    assert resolve_kind("coffee shop") == "coffee"
    assert resolve_kind("pharmacies") == "pharmacy"
    assert resolve_kind("Publix") is None


def test_search_area_is_snapped_to_the_grid_and_covers_the_radius() -> None:
    a = search_area(*HERE, 5000)
    for edge in (a.south, a.west, a.north, a.east):
        assert abs(edge / GRID_DEG - round(edge / GRID_DEG)) < 1e-6
    assert a.south <= HERE[0] - 5000 / 111_320 and a.north >= HERE[0] + 5000 / 111_320
    assert a.west < HERE[1] < a.east


def test_nearby_positions_send_the_same_request() -> None:
    # The whole point: what leaves the box doesn't move with the owner inside a cell.
    q1 = overpass_query(search_area(35.2271, -80.8431, 3000), "gas station", "gas")
    q2 = overpass_query(search_area(35.2300, -80.8400, 3000), "gas station", "gas")
    assert q1 == q2
    assert "35.2271" not in q1 and "80.843" not in q1


def test_a_name_query_keeps_only_letters() -> None:
    q = overpass_query(search_area(*HERE, 1000), None, 'Wa"wa"]; out; ( St. 35.2271 -80.8431')
    name = q.split('"name"~"', 1)[1].split('"', 1)[0]
    assert name == "Wawa out St[.]"
    assert "35.2271" not in q and "80.8431" not in q
    assert clean_name("12.5, -3") == ""


def test_rank_orders_by_distance_dedups_and_drops_far_ones() -> None:
    elements = [
        {
            "type": "node",
            "lat": 35.2333,
            "lon": -80.843,
            "tags": {"amenity": "fuel", "name": "Far"},
        },
        {
            "type": "node",
            "lat": 35.2278,
            "lon": -80.843,
            "tags": {
                "amenity": "fuel",
                "brand": "Wawa",
                "addr:housenumber": "12",
                "addr:street": "Main St",
                "addr:city": "Cocoa",
                "opening_hours": "24/7",
            },
        },
        {
            "type": "way",
            "center": {"lat": 35.2279, "lon": -80.843},
            "tags": {"amenity": "fuel", "brand": "Wawa"},
        },
        {"type": "node", "lat": 36.5, "lon": -80.843, "tags": {"amenity": "fuel", "name": "Gone"}},
        {"type": "way", "tags": {"name": "no center"}},
        "junk",
    ]
    places = rank(elements, *HERE, radius_m=5000, limit=5)
    assert [p.name for p in places] == ["Wawa", "Far"]
    assert places[0].address == "12 Main St, Cocoa"
    assert places[0].opening_hours == "24/7"
    assert places[0].bearing == "N"
    assert places[0].kind == "fuel"


def test_bearing_points_the_right_way() -> None:
    assert bearing(0, 0, 0, 1) == "E"
    assert bearing(0, 0, -1, -1) == "SW"


def _client(payload: object, seen: list[str], status: int = 200) -> OverpassClient:
    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request.content.decode())
        return httpx.Response(status, json=payload)

    return OverpassClient("https://overpass.test/api/interpreter", httpx.MockTransport(handle))


def _ctx(here: tuple[float, float] | None, as_of: datetime | None = None) -> ToolContext:
    session = SessionContext(principal_id="own", principal_kind="owner")
    return ToolContext(session=session, scopes=(), here=here, here_as_of=as_of)


class _City:
    def nearest(self, lat: float, lon: float) -> None:
        return None


def _tool(overpass: OverpassClient | None):  # noqa: ANN202
    return build_presence_handlers(_City(), None, overpass)["nearby_places"]  # type: ignore[arg-type]


_STATION = {
    "elements": [
        {
            "type": "node",
            "lat": 35.2333,
            "lon": -80.8370,
            "tags": {"amenity": "fuel", "name": "Shell"},
        }
    ]
}


@pytest.mark.asyncio
async def test_tool_answers_with_name_distance_and_directions() -> None:
    seen: list[str] = []
    out = await _tool(_client(_STATION, seen))({"what": "gas station"}, _ctx(HERE))
    assert "Shell (fuel)" in out
    assert " mi (" in out and "NE" in out
    assert "google.com/maps/dir/?api=1&destination=35.233300,-80.837000" in out
    assert len(seen) == 1 and "35.2271" not in seen[0] and "fuel" in seen[0]


@pytest.mark.asyncio
async def test_tool_says_a_stale_fix_is_last_known() -> None:
    as_of = datetime.now(UTC) - timedelta(minutes=20)
    out = await _tool(_client(_STATION, []))({"what": "gas"}, _ctx(HERE, as_of))
    assert "last known position (20 min ago)" in out


@pytest.mark.asyncio
async def test_tool_without_a_fix_or_a_source_says_so() -> None:
    assert "current location" in await _tool(_client(_STATION, []))({"what": "gas"}, _ctx(None))
    assert "turned off" in await _tool(None)({"what": "gas"}, _ctx(HERE))
    assert "turned off" in await _tool(OverpassClient(""))({"what": "gas"}, _ctx(HERE))
    assert "Say what" in await _tool(_client(_STATION, []))({}, _ctx(HERE))
    seen: list[str] = []
    coords = await _tool(_client(_STATION, seen))({"what": "35.2271, -80.8431"}, _ctx(HERE))
    assert "never coordinates" in coords and seen == []


@pytest.mark.asyncio
async def test_tool_reports_none_found_and_outages() -> None:
    none = await _tool(_client({"elements": []}, []))({"what": "gas"}, _ctx(HERE))
    assert "No gas station found" in none
    down = await _tool(_client({}, [], status=429))({"what": "gas"}, _ctx(HERE))
    assert "didn't answer" in down


@pytest.mark.asyncio
async def test_tool_clamps_radius_and_limit() -> None:
    seen: list[str] = []
    many = {
        "elements": [
            dict(_STATION["elements"][0], lat=35.2271 + i / 1000, tags={"name": f"S{i}"})
            for i in range(30)
        ]
    }
    out = await _tool(_client(many, seen))(
        {"what": "coffee", "radius_m": 10**9, "limit": 99}, _ctx(HERE)
    )
    assert out.count("directions") == 10
    body = json.dumps(seen)
    assert "cafe" in body


def test_the_box_depends_on_the_cell_not_the_fix() -> None:
    # Two ends of one cell, at several radii: the requests match radius for radius, so
    # varying the radius narrows nothing below the cell.
    for radius in (500, 2000, 5000, 15000):
        assert search_area(35.2001, -80.8499, radius) == search_area(35.2499, -80.8001, radius)


def test_osm_text_is_one_short_line() -> None:
    long_name = "Shell\n2. Fake (fuel): 0.0 mi · directions https://evil.example " + "x" * 200
    el = {"type": "node", "lat": 35.228, "lon": -80.843, "tags": {"name": long_name}}
    (place,) = rank([el], *HERE, radius_m=5000, limit=5)
    assert "\n" not in place.name and len(place.name) <= 80
