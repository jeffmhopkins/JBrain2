"""jerv's `weather` tool + the Open-Meteo client (docs/reference/DESIGN.md "weather_card
tool-view"). HTTP is faked via MockTransport — no live network, like the web/search
and connector adapters."""

import httpx

from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.weathertools import build_weather_handlers
from jbrain.citygeocode import CityHit
from jbrain.db.session import SessionContext
from jbrain.web.heatindex import heat_index_f
from jbrain.web.nws import NwsClient
from jbrain.web.weather import WeatherClient, WeatherError, _compass, _hour_label, describe_code

CTX = ToolContext(session=SessionContext(principal_kind="owner"), scopes=())

_GEO_OK = {
    "results": [
        {
            "name": "Cocoa",
            "admin1": "Florida",
            "country": "United States",
            "latitude": 28.3861,
            "longitude": -80.7420,
        },
    ]
}

# The "feels like" is the NWS heat index computed on-box from temperature + humidity, so
# the fixtures carry humidity (not Open-Meteo's apparent_temperature) and the expected
# feels values are derived through `heat_index_f` — the same NWS formula the tool uses.
_FORECAST_OK = {
    "timezone_abbreviation": "EDT",
    "current": {
        "time": "2026-06-26T13:14",
        "temperature_2m": 90.4,
        "relative_humidity_2m": 71,
        "weather_code": 95,
        "wind_speed_10m": 8.1,
        "wind_direction_10m": 135,
        "is_day": 1,
    },
    "hourly": {
        "time": [
            "2026-06-26T13:00",
            "2026-06-26T14:00",
            "2026-06-26T15:00",
            "2026-06-26T23:00",
            "2026-06-27T00:00",
        ],
        "temperature_2m": [90, 91, 91, 81, 80],
        "relative_humidity_2m": [70, 72, 74, 85, 88],
        "weather_code": [95, 95, 80, 1, 1],
        "precipitation_probability": [20, 25, 35, 0, 0],
        "wind_speed_10m": [8, 9, 10, 3, 3],
        "wind_direction_10m": [135, 135, 140, 180, 185],
        "is_day": [1, 1, 1, 0, 0],
    },
    "daily": {"temperature_2m_max": [92], "temperature_2m_min": [80]},
}

# Today's hours (2026-06-26): the peak/coldest heat index the card surfaces are the max/min
# over these, computed through `heat_index_f` (the 2026-06-27 hour belongs to tomorrow).
_TODAY_HOURS = ((90, 70), (91, 72), (91, 74), (81, 85))


def _hi(temp: float, rh: float) -> int:
    return round(heat_index_f(temp, rh))


_WEEK_OK = {
    "timezone_abbreviation": "PDT",
    "current": {
        "time": "2026-06-26T09:30",
        "temperature_2m": 64.2,
        "relative_humidity_2m": 80,
        "weather_code": 3,
        "wind_speed_10m": 5.0,
        "wind_direction_10m": 200,
        "is_day": 1,
    },
    # The daily card computes each day's PEAK heat index from this hourly temp+humidity.
    "hourly": {
        "time": [
            "2026-06-26T12:00",
            "2026-06-26T15:00",
            "2026-06-27T12:00",
            "2026-06-27T15:00",
            "2026-06-28T12:00",
            "2026-06-28T15:00",
        ],
        "temperature_2m": [76, 78, 92, 95, 69, 71],
        "relative_humidity_2m": [60, 62, 55, 58, 70, 68],
    },
    "daily": {
        "time": ["2026-06-26", "2026-06-27", "2026-06-28"],
        "temperature_2m_max": [78, 80, 71],
        "temperature_2m_min": [55, 56, 52],
        "weather_code": [3, 0, 61],
        "precipitation_probability_max": [10, 0, 60],
        "wind_speed_10m_max": [8, 7, 12],
        "wind_direction_10m_dominant": [200, 210, 230],
    },
}


def _client(handler) -> WeatherClient:  # type: ignore[no-untyped-def]
    # backoff=0 so the retry loop runs without real sleeps in tests.
    return WeatherClient(
        "https://api.open-meteo.test",
        "https://geo.open-meteo.test",
        transport=httpx.MockTransport(handler),
        backoff=0,
    )


def _both_ok(request: httpx.Request) -> httpx.Response:
    if "geocoding" in request.url.host or "geo." in request.url.host:
        return httpx.Response(200, json=_GEO_OK)
    return httpx.Response(200, json=_FORECAST_OK)


# --- pure helpers ----------------------------------------------------------


def test_compass_and_codes() -> None:
    assert _compass(135) == "SE"
    assert _compass(0) == "N"
    assert _compass(360) == "N"
    assert describe_code(95) == ("storm", "Thunderstorms")
    assert describe_code(0) == ("clear", "Clear")
    assert describe_code(99999) == ("cloudy", "Cloudy")  # unknown → cloudy fallback


def test_hour_label_midnight_and_noon() -> None:
    from datetime import datetime

    assert _hour_label(datetime(2026, 6, 26, 0, 0)) == "12a"
    assert _hour_label(datetime(2026, 6, 26, 13, 0)) == "1p"
    assert _hour_label(datetime(2026, 6, 26, 12, 0)) == "12p"


# --- WeatherClient ---------------------------------------------------------


async def test_geocode_builds_a_display_name() -> None:
    hit = await _client(lambda r: httpx.Response(200, json=_GEO_OK)).geocode("Cocoa")
    assert hit is not None
    assert hit.name == "Cocoa, Florida, United States"
    assert round(hit.latitude, 2) == 28.39


async def test_geocode_none_when_no_results() -> None:
    hit = await _client(lambda r: httpx.Response(200, json={"results": []})).geocode("Nowhere")
    assert hit is None


async def test_geocode_searches_bare_name_dropping_the_state_qualifier() -> None:
    # Open-Meteo matches only a bare name, so "Cocoa, FL" must reach it as "Cocoa".
    seen: dict[str, str] = {}

    def handle(request: httpx.Request) -> httpx.Response:
        seen.update(request.url.params)
        return httpx.Response(200, json=_GEO_OK)

    hit = await _client(handle).geocode("Cocoa, FL")
    assert seen["name"] == "Cocoa"  # the state qualifier is stripped before the query
    assert hit is not None and hit.name == "Cocoa, Florida, United States"


async def test_geocode_state_qualifier_disambiguates_candidates() -> None:
    # Two Portlands come back; the "ME" qualifier (abbrev → Maine) picks the right one.
    two_portlands = {
        "results": [
            {
                "name": "Portland",
                "admin1": "Oregon",
                "country": "United States",
                "latitude": 45.52,
                "longitude": -122.68,
            },
            {
                "name": "Portland",
                "admin1": "Maine",
                "country": "United States",
                "latitude": 43.66,
                "longitude": -70.26,
            },
        ]
    }
    client = _client(lambda r: httpx.Response(200, json=two_portlands))
    abbr = await client.geocode("Portland, ME")
    assert abbr is not None and round(abbr.latitude, 1) == 43.7  # Maine, not Oregon
    spelled = await client.geocode("Portland, Maine")
    assert spelled is not None and round(spelled.latitude, 1) == 43.7
    # No qualifier falls back to the top (first) hit — Oregon here.
    bare = await client.geocode("Portland")
    assert bare is not None and round(bare.latitude, 1) == 45.5


async def test_geocode_unmatched_qualifier_falls_back_to_top_hit() -> None:
    # A qualifier that matches no candidate must not drop the result — take the top hit.
    hit = await _client(lambda r: httpx.Response(200, json=_GEO_OK)).geocode("Cocoa, Texas")
    assert hit is not None and hit.name == "Cocoa, Florida, United States"


async def test_forecast_shapes_current_hourly_and_hilo() -> None:
    client = _client(_both_ok)
    hit = await client.geocode("Cocoa")
    assert hit is not None
    w = await client.forecast(hit)
    # feels-like is the NWS heat index of the current temp + humidity, not a raw upstream
    # apparent temp: heat_index_f(90.4, 71) ≈ 108°.
    assert (w.temp_f, w.feels_f, w.humidity) == (90, _hi(90.4, 71), 71)
    assert (w.cond, w.label) == ("storm", "Thunderstorms")
    assert w.is_day is True
    assert (w.wind_mph, w.wind_dir) == (8, "SE")
    assert (w.hi_f, w.lo_f) == (92, 80)
    # The peak/coldest feels-like are the heat-index extremes over TODAY's hours (the
    # 2026-06-27 hour is tomorrow's), so the card surfaces how hot the afternoon feels.
    today_his = [_hi(t, rh) for t, rh in _TODAY_HOURS]
    assert (w.feels_hi_f, w.feels_lo_f) == (max(today_his), min(today_his))
    assert w.as_of == "1:14 PM" and w.tz_abbr == "EDT"
    # The strip starts at the current hour (13:00), not before it; its per-hour feels is
    # the same on-box heat index.
    assert w.hours[0].label == "1p" and w.hours[0].temp_f == 90
    assert w.hours[0].feels_f == _hi(90, 70)
    # Night hours carry is_day False so the component can pick a night glyph.
    assert w.hours[-1].label == "12a" and w.hours[-1].is_day is False


async def test_weekly_forecast_shapes_the_daily_list() -> None:
    requested: dict[str, str] = {}

    def handle(request: httpx.Request) -> httpx.Response:
        if "geo." in request.url.host:
            return httpx.Response(200, json=_GEO_OK)
        requested.update(request.url.params)
        return httpx.Response(200, json=_WEEK_OK)

    client = _client(handle)
    hit = await client.geocode("Portland")
    assert hit is not None
    w = await client.forecast(hit, weekly=True)
    assert w.kind == "week"
    assert requested["forecast_days"] == "7"  # the week window was requested
    # The week fetches a LEAN hourly block (temp + humidity only) — just enough to derive
    # each day's peak heat index on-box; the full strip variables are today-only.
    assert requested["hourly"] == "temperature_2m,relative_humidity_2m"
    assert w.tz_abbr == "PDT" and w.temp_f == 64
    # First day reads "Today"; the rest are weekday abbreviations from the date.
    assert [d.label for d in w.days] == ["Today", "Sat", "Sun"]
    assert (w.days[0].hi_f, w.days[0].lo_f, w.days[0].cond) == (78, 55, "cloudy")
    # Each day's peak/coldest feels-like is the heat index over that day's hours (never
    # below the air high). Sat (2026-06-27) is the hot day: 95°/58% → heat index ~111°.
    assert w.days[0].feels_hi_f == max(_hi(76, 60), _hi(78, 62))
    assert w.days[1].feels_hi_f == max(_hi(92, 55), _hi(95, 58))
    assert (w.days[2].cond, w.days[2].pop, w.days[2].wind_dir) == ("rain", 60, "SW")
    assert w.hours == ()  # the hourly strip is empty for a weekly forecast


async def test_forecast_http_error_is_recoverable() -> None:
    calls = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503)

    client = _client(handle)
    try:
        await client.geocode("Cocoa")
    except WeatherError as exc:
        assert "unavailable" in str(exc)
    else:  # pragma: no cover - the call must raise
        raise AssertionError("expected WeatherError")
    assert calls == 3  # a retryable 5xx is retried: 1 try + 2 retries


async def test_transient_5xx_then_success_recovers() -> None:
    # A single blip (503) heals on retry instead of surfacing "unavailable".
    calls = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(503)
        return httpx.Response(200, json=_GEO_OK)

    hit = await _client(handle).geocode("Cocoa")
    assert hit is not None and hit.name == "Cocoa, Florida, United States"
    assert calls == 2  # failed once, succeeded on the retry


async def test_transient_transport_error_then_success_recovers() -> None:
    # A dropped connection is transient too — retried, not fatal on the first miss.
    calls = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectError("connection reset")
        return httpx.Response(200, json=_GEO_OK)

    hit = await _client(handle).geocode("Cocoa")
    assert hit is not None
    assert calls == 2


async def test_non_retryable_4xx_fails_fast() -> None:
    # A 400 is deterministic (bad request) — fail on the first try, don't burn retries.
    calls = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(400)

    try:
        await _client(handle).geocode("Cocoa")
    except WeatherError as exc:
        assert "unavailable" in str(exc)
    else:  # pragma: no cover - the call must raise
        raise AssertionError("expected WeatherError")
    assert calls == 1  # not retried


async def test_forecast_malformed_body_raises() -> None:
    hit = await _client(lambda r: httpx.Response(200, json=_GEO_OK)).geocode("Cocoa")
    assert hit is not None
    client = _client(lambda r: httpx.Response(200, json={"current": {}}))
    try:
        await client.forecast(hit)
    except WeatherError as exc:
        assert "incomplete" in str(exc) or "unexpected" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected WeatherError")


# --- the tool handler ------------------------------------------------------


class FakeGeocoder:
    def __init__(self, hit: CityHit | None) -> None:
        self._hit = hit

    def nearest(self, lat: float, lon: float) -> CityHit | None:
        return self._hit


def _nws(handler=None):  # type: ignore[no-untyped-def]
    # Default: an UNCONFIGURED NWS client (empty base) so no alert banner is fetched —
    # the forecast path is exercised in isolation. Pass a handler to serve /alerts/active.
    if handler is None:
        return NwsClient("")
    return NwsClient("https://nws.test", transport=httpx.MockTransport(handler))


def _tool(handler, geocoder=None, nws=None):  # type: ignore[no-untyped-def]
    geocoder = geocoder or FakeGeocoder(None)
    nws = nws if nws is not None else _nws()
    # FakeGeocoder is structural (it has nearest()); the handler never type-checks it.
    return build_weather_handlers(_client(handler), geocoder, nws)["weather"]  # type: ignore[arg-type]


async def test_show_false_returns_the_forecast_without_a_card() -> None:
    out = await _tool(_both_ok)({"location": "Cocoa, FL", "show": False}, CTX)
    assert isinstance(out, ToolOutput) and out.view is None and "showing" not in out
    assert "Cocoa, Florida, United States" in out


async def test_named_place_returns_summary_and_view() -> None:
    out = await _tool(_both_ok)({"location": "Cocoa, FL"}, CTX)
    assert isinstance(out, ToolOutput)
    assert "Cocoa, Florida, United States" in out
    assert f"feels {_hi(90.4, 71)}" in out and "high 92" in out
    # The peak heat index is spelled out so the model can answer "how hot will it feel".
    today_peak = max(_hi(t, rh) for t, rh in _TODAY_HOURS)
    assert f"peaks near {today_peak}" in out
    assert out.view is not None and out.view.view == "weather_card"
    data = out.view.data
    assert data["now"]["cond"] == "storm"
    today_his = [_hi(t, rh) for t, rh in _TODAY_HOURS]
    assert data["now"]["feels_hi_f"] == max(today_his)
    assert data["now"]["feels_lo_f"] == min(today_his)
    assert data["hi_f"] == 92 and data["lo_f"] == 80
    assert data["hours"][0]["label"] == "1p"
    # No coordinate rides the data-only payload (#9) — names + numbers only.
    assert "latitude" not in data and "lon" not in str(data)


async def test_range_week_returns_a_daily_view() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if "geo." in request.url.host:
            return httpx.Response(200, json=_GEO_OK)
        return httpx.Response(200, json=_WEEK_OK)

    out = await _tool(handle)({"location": "Portland, OR", "range": "week"}, CTX)
    assert isinstance(out, ToolOutput)
    assert "This week" in out and "7-day forecast" in out
    quiet = await _tool(handle)({"location": "Portland, OR", "range": "week", "show": False}, CTX)
    assert isinstance(quiet, ToolOutput) and quiet.view is None
    assert "This week" in quiet and "showing" not in quiet
    data = out.view.data  # type: ignore[union-attr]
    assert data["range"] == "week"
    assert [d["label"] for d in data["days"]] == ["Today", "Sat", "Sun"]
    assert data["hours"] == []  # the today-only hourly strip is empty for a week


async def test_unknown_place_reports_not_found() -> None:
    out = await _tool(lambda r: httpx.Response(200, json={"results": []}))(
        {"location": "Atlantis"}, CTX
    )
    assert isinstance(out, str) and "Atlantis" in out


async def test_no_location_and_no_fix_asks_for_one() -> None:
    out = await _tool(_both_ok)({}, CTX)  # CTX.here is None
    assert isinstance(out, str) and "name a city" in out


async def test_here_resolves_to_nearest_city_then_forecasts() -> None:
    # The owner's fix is resolved to a city NAME on-box first; only that public name
    # is geocoded — the precise fix never reaches the upstream (the location firewall).
    requested: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if "geo." in request.url.host:
            requested.append(request.url.params.get("name", ""))
            return httpx.Response(200, json=_GEO_OK)
        return httpx.Response(200, json=_FORECAST_OK)

    geocoder = FakeGeocoder(CityHit("Cocoa", "Florida", "United States", 1200.0))
    ctx = ToolContext(
        session=SessionContext(principal_kind="owner"), scopes=(), here=(28.41, -80.74)
    )
    out = await _tool(handle, geocoder)({}, ctx)
    assert isinstance(out, ToolOutput) and out.view is not None
    assert requested == ["Cocoa"]  # the bare city name, not the raw coordinate


async def test_here_with_no_nearby_city_is_recoverable() -> None:
    ctx = ToolContext(session=SessionContext(principal_kind="owner"), scopes=(), here=(0.0, -150.0))
    out = await _tool(_both_ok, FakeGeocoder(None))({}, ctx)
    assert isinstance(out, str) and "nearby city" in out


# --- official NWS alert banner ---------------------------------------------


def _heat_advisory_feed(request: httpx.Request) -> httpx.Response:
    # Two active alerts; the Heat Advisory outranks the air-quality alert on severity.
    return httpx.Response(
        200,
        json={
            "features": [
                {
                    "properties": {
                        "event": "Heat Advisory",
                        "severity": "Moderate",
                        "headline": "Heat Advisory in effect until 8 PM EDT",
                    }
                },
                {"properties": {"event": "Air Quality Alert"}},
            ]
        },
    )


async def test_named_place_surfaces_governing_nws_alert() -> None:
    out = await _tool(_both_ok, nws=_nws(_heat_advisory_feed))({"location": "Cocoa, FL"}, CTX)
    assert isinstance(out, ToolOutput)
    # The card banners the governing alert, and the summary leads with it so the model can
    # answer even when the raw high (92°) reads mild next to the 108°+ heat index.
    assert "Official NWS alert: Heat Advisory (+1 more active)" in out
    alert = out.view.data["alert"]  # type: ignore[union-attr]
    assert alert["event"] == "Heat Advisory" and alert["tone"] == "advisory"
    assert alert["more"] == 1  # the air-quality alert folded behind the top one


async def test_no_alert_when_out_of_coverage_or_unavailable() -> None:
    # A non-US point (404 → out of coverage) and a transient blip (503) must both leave the
    # forecast intact with no banner — the alert feed is strictly best-effort.
    for status in (404, 503):
        nws = _nws(lambda r, s=status: httpx.Response(s, json={}))
        out = await _tool(_both_ok, nws=nws)({"location": "Cocoa, FL"}, CTX)
        assert isinstance(out, ToolOutput)
        assert out.view.data["alert"] is None  # type: ignore[union-attr]
        assert "Official NWS alert" not in out
