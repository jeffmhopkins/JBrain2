"""The external reverse-geocoder client + its address flattening (Phase 7 Wave 4b).
HTTP is faked with an httpx MockTransport — CI never calls a real geocoder."""

import httpx

from jbrain.geocode import NominatimReverseClient, format_address


def test_format_address_joins_populated_parts_in_order() -> None:
    props = {
        "name": "Home",
        "housenumber": "10",
        "street": "Main St",
        "city": "Townsville",
        "state": "NY",
        "postcode": "12345",
        "country": "USA",
    }
    assert format_address(props) == "Home, 10 Main St, Townsville, NY, 12345, USA"


def test_format_address_drops_blanks_and_adjacent_repeats() -> None:
    # A feed often echoes name == street; the dup collapses, blanks vanish.
    assert format_address({"name": "Cafe", "street": "Cafe", "city": "Metropolis"}) == (
        "Cafe, Metropolis"
    )
    assert format_address({}) == ""


def test_external_reverse_disabled_when_unconfigured() -> None:
    client = NominatimReverseClient("")
    assert client.enabled is False


async def test_external_reverse_returns_display_name() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/reverse"
        assert request.url.params["lat"] == "40.0"
        return httpx.Response(200, json={"display_name": "10 Main St, Townsville, NY"})

    client = NominatimReverseClient("http://geo", transport=httpx.MockTransport(handler))
    assert client.enabled is True
    assert await client.reverse(40.0, -74.0) == "10 Main St, Townsville, NY"


async def test_external_reverse_understands_geojson() -> None:
    feature = {"properties": {"name": "Office", "city": "Metropolis"}}
    client = NominatimReverseClient(
        "http://geo",
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"features": [feature]})),
    )
    assert await client.reverse(41.0, -75.0) == "Office, Metropolis"


async def test_external_reverse_none_on_error_or_miss() -> None:
    boom = NominatimReverseClient(
        "http://geo", transport=httpx.MockTransport(lambda _r: httpx.Response(502))
    )
    assert await boom.reverse(0.0, 0.0) is None
    empty = NominatimReverseClient(
        "http://geo", transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={}))
    )
    assert await empty.reverse(0.0, 0.0) is None


async def test_search_reads_hits_and_skips_broken_ones() -> None:
    from jbrain.geocode import NominatimSearchClient

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/search"
        assert request.url.params["viewbox"] == "-81.000000,35.000000,-80.500000,35.500000"
        return httpx.Response(
            200,
            json=[
                {"lat": "x", "lon": "1"},
                {"lat": "35.2", "lon": "-80.8", "display_name": "  Somewhere,\n NC "},
                {
                    "lat": "35.3",
                    "lon": "-80.7",
                    "name": "Main Library",
                    "address": {
                        "house_number": "310",
                        "road": "North Tryon Street",
                        "city": "Charlotte",
                        "state": "North Carolina",
                        "postcode": "28202",
                    },
                },
            ],
        )

    client = NominatimSearchClient("https://nominatim.test", httpx.MockTransport(handler))
    hits = await client.search("library", (-81.0, 35.0, -80.5, 35.5))
    assert hits is not None and [h.label for h in hits] == [
        "Somewhere, NC",
        "Main Library, 310 North Tryon Street, Charlotte, North Carolina 28202",
    ]
    assert hits[1].locality == "Charlotte, North Carolina 28202"
    assert hits[0].locality == ""


async def test_search_off_or_down_is_none() -> None:
    from jbrain.geocode import NominatimSearchClient

    assert await NominatimSearchClient("").search("x") is None
    down = NominatimSearchClient(
        "https://nominatim.test", httpx.MockTransport(lambda r: httpx.Response(500))
    )
    assert await down.search("x") is None
