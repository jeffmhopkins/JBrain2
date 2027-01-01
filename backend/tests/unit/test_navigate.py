"""jerv's `navigate`: the nearest match for an address or a kind of place, turned into a
Google Maps navigation link and a card, with no question back. HTTP is faked."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.presencetools import NAV_VIEW, build_presence_handlers, directions_url
from jbrain.db.session import SessionContext
from jbrain.geocode import NominatimSearchClient
from jbrain.nearbyplaces import OverpassClient

HERE = (35.2271, -80.8431)


class _City:
    def nearest(self, lat: float, lon: float) -> None:
        return None


def _ctx(
    here: tuple[float, float] | None = HERE,
    note: str | None = None,
    as_of: datetime | None = None,
) -> ToolContext:
    session = SessionContext(principal_id="own", principal_kind="owner")
    return ToolContext(session=session, scopes=(), here=here, here_as_of=as_of, location_note=note)


def _overpass(payload: object, seen: list[str], status: int = 200) -> OverpassClient:
    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request.content.decode())
        return httpx.Response(status, json=payload)

    return OverpassClient("https://overpass.test/api/interpreter", httpx.MockTransport(handle))


def _nominatim(payload: object, seen: list[httpx.Request], status: int = 200):  # noqa: ANN202
    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json=payload)

    return NominatimSearchClient("https://nominatim.test", httpx.MockTransport(handle))


def _tool(
    overpass: OverpassClient | None = None, forward: NominatimSearchClient | None = None
) -> Callable[[dict, ToolContext], Awaitable[ToolOutput]]:
    handler = build_presence_handlers(_City(), None, overpass, forward)["navigate"]  # type: ignore[arg-type]

    async def run(arguments: dict, ctx: ToolContext) -> ToolOutput:
        out = await handler(arguments, ctx)
        assert isinstance(out, ToolOutput)
        return out

    return run


def _hit(lat: float, lon: float, town: str, number: str | None = "6") -> dict:
    address = {"road": "Elm Street", "city": town, "state": "North Carolina", "postcode": "28202"}
    if number:
        address["house_number"] = number
    return {
        "lat": str(lat),
        "lon": str(lon),
        "display_name": f"Elm Street, {town}, North Carolina, United States",
        "address": address,
    }


def _params(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}


def test_directions_url_starts_turn_by_turn() -> None:
    url = directions_url("6 Elm Street, Charlotte", "driving")
    assert url.startswith("https://www.google.com/maps/dir/?")
    assert _params(url) == {
        "api": "1",
        "destination": "6 Elm Street, Charlotte",
        "travelmode": "driving",
        "dir_action": "navigate",
    }


@pytest.mark.asyncio
async def test_an_address_in_several_towns_goes_to_the_nearest_without_asking() -> None:
    seen: list[httpx.Request] = []
    far = _hit(36.0726, -79.7920, "Greensboro")
    near = _hit(35.2300, -80.8400, "Charlotte")
    out = await _tool(forward=_nominatim([far, near], seen))({"to": "6 Elm Street"}, _ctx())
    assert out.view is not None and out.view.view == NAV_VIEW
    data = out.view.data
    assert "Charlotte" in data["address"]
    assert _params(data["url"])["destination"] == "6 Elm Street, Charlotte, North Carolina 28202"
    assert data["distance_m"] < 1000
    assert "nearest match" in out and "don't ask which one" in out
    # Only the owner's words and the snapped square go out, never the fix itself.
    params = seen[0].url.params
    assert params["q"] == "6 Elm Street"
    assert params["bounded"] == "1"
    assert len(seen) == 1
    assert "35.2271" not in str(seen[0].url) and "-80.8431" not in str(seen[0].url)
    assert seen[0].headers["user-agent"].startswith("jbrain-navigate")


@pytest.mark.asyncio
async def test_the_nearest_pharmacy_goes_to_its_own_point() -> None:
    seen: list[str] = []
    payload = {
        "elements": [
            {
                "type": "node",
                "lat": 35.30,
                "lon": -80.84,
                "tags": {"amenity": "pharmacy", "name": "Far Rx"},
            },
            {
                "type": "node",
                "lat": 35.2280,
                "lon": -80.8420,
                "tags": {"amenity": "pharmacy", "name": "Near Rx", "addr:street": "Elm Street"},
            },
        ]
    }
    forward_seen: list[httpx.Request] = []
    tool = _tool(_overpass(payload, seen), _nominatim([], forward_seen))
    out = await tool({"to": "the nearest pharmacy near me"}, _ctx())
    assert out.view is not None
    assert out.view.data["name"] == "Near Rx"
    assert _params(out.view.data["url"])["destination"] == "35.228000,-80.842000"
    assert "%22amenity%22%3D%22pharmacy%22" in seen[-1]
    assert not forward_seen


@pytest.mark.asyncio
async def test_a_kind_with_no_fix_says_so_rather_than_guessing() -> None:
    out = await _tool(_overpass({"elements": []}, []))({"to": "gas station"}, _ctx(here=None))
    assert "current location" in out and out.view is None


@pytest.mark.asyncio
async def test_a_kind_with_the_switch_off_says_the_switch() -> None:
    note = "The owner has turned location sharing off."
    out = await _tool(_overpass({"elements": []}, []))({"to": "coffee"}, _ctx(note=note))
    assert out == note


@pytest.mark.asyncio
async def test_an_address_with_no_fix_takes_the_top_match() -> None:
    hits = [_hit(36.07, -79.79, "Greensboro"), _hit(35.23, -80.84, "Charlotte")]
    seen: list[httpx.Request] = []
    out = await _tool(forward=_nominatim(hits, seen))({"to": "6 Elm Street"}, _ctx(here=None))
    assert out.view is not None and "Greensboro" in out.view.data["address"]
    assert out.view.data["distance_m"] is None
    assert "viewbox" not in seen[0].url.params
    assert "no location to rank by" in out


@pytest.mark.asyncio
async def test_a_name_osm_lacks_near_the_owner_falls_back_to_the_address_search() -> None:
    hit = {
        "lat": "28.5729",
        "lon": "-80.6490",
        "name": "Kennedy Space Center",
        "display_name": "Kennedy Space Center, Florida",
    }
    forward_seen: list[httpx.Request] = []
    tool = _tool(_overpass({"elements": []}, []), _nominatim([hit], forward_seen))
    out = await tool({"to": "Kennedy Space Center"}, _ctx())
    assert out.view is not None
    assert out.view.data["name"] == "Kennedy Space Center"
    assert forward_seen


@pytest.mark.asyncio
async def test_show_false_returns_the_link_without_a_card() -> None:
    hits = [_hit(35.23, -80.84, "Charlotte")]
    out = await _tool(forward=_nominatim(hits, []))({"to": "6 Elm Street", "show": False}, _ctx())
    assert out.view is None
    assert "https://www.google.com/maps/dir/?" in out and "not opened" in out


@pytest.mark.asyncio
async def test_a_road_without_the_number_keeps_the_owners_words() -> None:
    hits = [_hit(35.23, -80.84, "Charlotte", number=None)]
    out = await _tool(forward=_nominatim(hits, []))({"to": "6070 Elm Street"}, _ctx())
    assert out.view is not None
    assert _params(out.view.data["url"])["destination"].startswith("6070 Elm Street, Charlotte")


@pytest.mark.asyncio
async def test_travel_mode_rides_along_and_a_bad_one_means_driving() -> None:
    hits = [_hit(35.23, -80.84, "Charlotte")]
    tool = _tool(forward=_nominatim(hits, []))
    walk = await tool({"to": "6 Elm Street", "travel_mode": "walking"}, _ctx())
    odd = await tool({"to": "6 Elm Street", "travel_mode": "teleport"}, _ctx())
    assert walk.view is not None and _params(walk.view.data["url"])["travelmode"] == "walking"
    assert odd.view is not None and _params(odd.view.data["url"])["travelmode"] == "driving"


@pytest.mark.asyncio
async def test_a_stale_fix_is_named_as_last_known() -> None:
    hits = [_hit(35.23, -80.84, "Charlotte")]
    as_of = datetime.now(UTC) - timedelta(minutes=20)
    out = await _tool(forward=_nominatim(hits, []))({"to": "6 Elm Street"}, _ctx(as_of=as_of))
    assert "last known position (20 min ago)" in out


@pytest.mark.asyncio
async def test_an_outage_says_try_again_and_nothing_found_asks_for_the_town() -> None:
    down = await _tool(forward=_nominatim({}, [], status=503))({"to": "6 Elm Street"}, _ctx())
    assert "didn't answer" in down and down.view is None
    none = await _tool(forward=_nominatim([], []))({"to": "6 Elm Street"}, _ctx())
    assert "Ask the owner for the town" in none
    blank = await _tool()({"to": "  "}, _ctx())
    assert "Say where to go" in blank


@pytest.mark.asyncio
async def test_nothing_is_sent_when_both_lookups_are_off() -> None:
    out = await _tool(OverpassClient(""), NominatimSearchClient(""))({"to": "6 Elm Street"}, _ctx())
    assert out.view is None


@pytest.mark.asyncio
async def test_an_empty_square_widens_to_the_whole_map() -> None:
    seen: list[httpx.Request] = []
    answers = iter([[], [_hit(36.07, -79.79, "Greensboro")]])

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=next(answers))

    forward = NominatimSearchClient("https://nominatim.test", httpx.MockTransport(handle))
    out = await _tool(forward=forward)({"to": "6 Elm Street"}, _ctx())
    assert out.view is not None and "Greensboro" in out.view.data["address"]
    assert [r.url.params["bounded"] for r in seen] == ["1", "0"]


@pytest.mark.asyncio
async def test_a_name_with_a_number_is_still_a_branch_to_find() -> None:
    seen: list[str] = []
    payload = {
        "elements": [
            {
                "type": "node",
                "lat": 35.228,
                "lon": -80.842,
                "tags": {"shop": "convenience", "name": "7-Eleven"},
            }
        ]
    }
    forward_seen: list[httpx.Request] = []
    out = await _tool(_overpass(payload, seen), _nominatim([], forward_seen))(
        {"to": "7-Eleven"}, _ctx()
    )
    assert out.view is not None and out.view.data["name"] == "7-Eleven"
    assert seen and not forward_seen


@pytest.mark.asyncio
async def test_a_bare_street_name_is_an_address_not_a_business() -> None:
    overpass_seen: list[str] = []
    forward_seen: list[httpx.Request] = []
    hits = [_hit(35.23, -80.84, "Charlotte", number=None)]
    tool = _tool(_overpass({"elements": []}, overpass_seen), _nominatim(hits, forward_seen))
    out = await tool({"to": "Elm Street"}, _ctx())
    assert out.view is not None and not overpass_seen and forward_seen


@pytest.mark.asyncio
async def test_a_kind_with_the_place_search_off_says_it_is_off() -> None:
    out = await _tool(OverpassClient(""), _nominatim([], []))({"to": "pharmacy"}, _ctx())
    assert "turned off" in out
