"""GrowBot brain tools (api/growbot_brain.py): the gate on every call (a phone the owner turned
brain access on for, holding the persona now), the owner's unscoped context behind it, the
short dated lines a search answers with, a note filed like a PWA note, and the call log row
each call leaves. Fakes for the personas, search, notes and the log: no database.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jbrain.api import growbot_brain
from jbrain.api.internal_auth import require_growbot
from jbrain.citygeocode import CityHit
from jbrain.db.session import SessionContext
from jbrain.growbot import lookups
from jbrain.growbot.calls import CallRecord
from jbrain.locations import FixPoint, LatestPlace, NearbyPlace, NearestFix
from jbrain.locations.appsource import Sharing
from jbrain.notes.service import UnknownDomain
from jbrain.search.service import SearchResponse, SearchResult, WikiSearchResult
from jbrain.web.search import SearchHit, WebSearchError
from jbrain.web.search import SearchResult as WebResult
from tests.unit.fakes import FakeAppSource

PID = "0b7c2f4e-1a2b-4c3d-8e9f-0a1b2c3d4e5f"
PHONE = "phone-aaaaaaaaaaaaaaaa"
OTHER = "phone-bbbbbbbbbbbbbbbb"
OWNER_ID = "7a1b2c3d-0000-4000-8000-000000000001"


class _Personas:
    def __init__(self) -> None:
        self.asked: list[tuple[str, str]] = []

    async def brain_ok(self, ctx: SessionContext, pid: str, phone_id: str) -> bool:
        self.asked.append((pid, phone_id))
        return pid == PID and phone_id == PHONE


def _note(snippet: str, day: int = 3) -> SearchResult:
    return SearchResult(
        note_id="n1",
        chunk_id="c1",
        snippet=snippet,
        match="both",
        score=1.0,
        domain="health",
        destination=None,
        created_at=datetime(2026, 11, day, tzinfo=UTC),
        body_preview="the preview",
        attachment_count=0,
        source_kind="note",
        source_anchor=None,
    )


class _Search:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.asked: list[tuple[SessionContext, str, str | None, int]] = []

    async def search(
        self, ctx: SessionContext, q: str, domain: str | None, limit: int
    ) -> SearchResponse:
        self.asked.append((ctx, q, domain, limit))
        if self.fail:
            raise RuntimeError("embedder down")
        wiki = WikiSearchResult(
            article_id="a1",
            title="Furnace",
            blurb="The furnace filter is 16x25x1.",
            entity_kind="thing",
            domain="general",
            snippet="",
            match="both",
            score=2.0,
        )
        long = "word " * 80
        return SearchResponse(
            degraded=False,
            results=[wiki, _note("Saw the <b>hematologist</b>, all fine."), _note(long), _note("")]
            + [_note("five"), _note("six")],
        )


class _Notes:
    def __init__(self, created: bool = True, unknown: bool = False) -> None:
        self.created = created
        self.unknown = unknown
        self.made: list[tuple[SessionContext, dict[str, Any]]] = []

    async def create_note(self, ctx: SessionContext, **kw: Any) -> tuple[Any, bool]:
        if self.unknown:
            raise UnknownDomain("general")
        self.made.append((ctx, kw))
        return SimpleNamespace(id="note-1", domain=kw["domain"]), self.created


class _Log:
    def __init__(self) -> None:
        self.rows: list[CallRecord] = []

    async def record(self, ctx: SessionContext, rec: CallRecord) -> None:
        self.rows.append(rec)


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    owner: dict[str, str | None] = {"id": OWNER_ID}
    events: list[dict[str, Any]] = []

    async def owner_id(maker: Any) -> str | None:
        return owner["id"]

    async def emit(maker: Any, ctx: SessionContext, **kw: Any) -> None:
        events.append({"ctx": ctx, **kw})

    monkeypatch.setattr(growbot_brain, "owner_principal_id", owner_id)
    monkeypatch.setattr(growbot_brain.wf_events, "emit_event", emit)
    app = FastAPI()
    app.include_router(growbot_brain.internal_router, prefix="/internal")
    app.dependency_overrides[require_growbot] = lambda: None
    w = SimpleNamespace(
        app=app,
        owner=owner,
        events=events,
        personas=_Personas(),
        search=_Search(),
        notes=_Notes(),
        log=_Log(),
    )
    app.state.session_maker = object()
    app.state.growbot_personas = w.personas
    app.state.search_service = w.search
    app.state.notes_repo = w.notes
    app.state.growbot_calls = w.log
    w.client = TestClient(app)
    return w


def _settle() -> None:
    asyncio.run(asyncio.sleep(0))


WHO = {"persona": PID, "phone": PHONE}


@pytest.mark.parametrize("route", ["search", "note"])
@pytest.mark.parametrize(
    ("who", "status"),
    [
        ({"persona": PID, "phone": "x"}, 401),
        ({"persona": "p" * 65, "phone": PHONE}, 401),
        ({"persona": PID, "phone": OTHER}, 403),
        ({"persona": "not-a-uuid", "phone": PHONE}, 403),
    ],
)
def test_only_the_phone_the_owner_chose_gets_through(
    world: SimpleNamespace, route: str, who: dict[str, str], status: int
) -> None:
    r = world.client.post(f"/internal/growbot/brain/{route}", json={**who, "q": "x", "text": "x"})
    assert r.status_code == status
    assert world.search.asked == [] and world.notes.made == [] and world.log.rows == []


@pytest.mark.parametrize("route", ["search", "note"])
def test_a_box_with_no_owner_lets_nothing_through(world: SimpleNamespace, route: str) -> None:
    world.owner["id"] = None
    r = world.client.post(f"/internal/growbot/brain/{route}", json={**WHO, "q": "x", "text": "x"})
    assert r.status_code == 403 and r.json() == {"detail": "off"}


def test_the_route_needs_the_growbot_token() -> None:
    assert any(
        getattr(d, "dependency", None) is require_growbot
        for d in growbot_brain.internal_router.dependencies
    )


def test_a_search_runs_as_the_owner_across_every_domain_and_answers_short(
    world: SimpleNamespace,
) -> None:
    """Owner, 2026-11-13: "searching notes should not be domain restricted with owner key"."""
    r = world.client.post("/internal/growbot/brain/search", json={**WHO, "q": "  furnace  filter "})
    assert r.status_code == 200
    [(ctx, q, domain, limit)] = world.search.asked
    assert ctx == SessionContext(principal_id=OWNER_ID, principal_kind="owner")
    assert not ctx.owner_scoped and ctx.domain_scopes == ()
    assert (q, domain, limit) == ("furnace filter", None, growbot_brain.HITS)
    got = r.json()
    lines = got["text"].split("\n")
    assert got["n"] == 4 == len(lines)
    assert lines[0] == "- (wiki: Furnace) The furnace filter is 16x25x1."
    assert lines[1] == "- (2026-11-03) Saw the hematologist, all fine."
    assert lines[2].endswith("…") and len(lines[2]) < growbot_brain.HIT_CHARS + 20
    assert lines[3] == "- (2026-11-03) the preview"
    _settle()
    [row] = world.log.rows
    assert (row.kind, row.ok, row.model, row.persona_id) == ("brain", True, "search", PID)
    assert row.request == {"asked": "furnace filter"} and row.reply == got["text"]


def test_an_empty_search_and_a_search_that_fails(world: SimpleNamespace) -> None:
    assert world.client.post("/internal/growbot/brain/search", json=WHO).status_code == 400
    world.search.fail = True
    r = world.client.post("/internal/growbot/brain/search", json={**WHO, "q": "x"})
    assert r.status_code == 503
    _settle()
    [row] = world.log.rows
    assert not row.ok and row.error == "RuntimeError"


def test_a_note_is_filed_like_a_pwa_note_and_marked_as_the_creatures(
    world: SimpleNamespace,
) -> None:
    r = world.client.post(
        "/internal/growbot/brain/note", json={**WHO, "text": "  Furnace filter is 16x25.  "}
    )
    assert r.status_code == 200 and r.json() == {"ok": True}
    [(ctx, kw)] = world.notes.made
    assert ctx.principal_id == OWNER_ID and not ctx.owner_scoped
    assert kw["body"] == "Furnace filter is 16x25." and kw["domain"] == "general"
    assert kw["provenance"] == "agent" and kw["source_ref"] == f"growbot:{PID}"
    assert kw["client_id"].startswith("growbot-")
    [ev] = world.events
    assert ev["payload"] == {"note_id": "note-1"} and ev["principal_id"] == OWNER_ID
    _settle()
    [row] = world.log.rows
    assert (row.kind, row.model, row.reply) == ("brain", "note", "note-1")


def test_a_replayed_note_starts_no_second_ingest(world: SimpleNamespace) -> None:
    world.notes.created = False
    assert world.client.post("/internal/growbot/brain/note", json={**WHO, "text": "x"}).json() == {
        "ok": True
    }
    assert world.events == []


def test_an_empty_note_and_one_the_box_cannot_file(world: SimpleNamespace) -> None:
    assert world.client.post("/internal/growbot/brain/note", json=WHO).status_code == 400
    world.notes.unknown = True
    r = world.client.post("/internal/growbot/brain/note", json={**WHO, "text": "x"})
    assert r.status_code == 503


def test_a_creature_filing_note_after_note_is_stopped(world: SimpleNamespace) -> None:
    """Security review, 2026-11-13: a looping or prompt-injected creature could flood the notes
    and the ingest behind them. Six in ten minutes per persona, then a refusal it can own up to."""
    codes = [
        world.client.post("/internal/growbot/brain/note", json={**WHO, "text": f"n{i}"}).status_code
        for i in range(7)
    ]
    assert codes == [200] * 6 + [429]
    assert len(world.notes.made) == 6
    assert world.log.rows[-1].kind == "brain"


# ---- the web and where (jbrain.growbot.lookups), on the same gate


class _Web:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.asked: list[tuple[str, int]] = []

    async def search(self, query: str, limit: int) -> WebResult:
        self.asked.append((query, limit))
        if self.fail:
            raise WebSearchError("searxng down")
        return WebResult(
            hits=[
                SearchHit(
                    title="Forecast", url="https://a.example", snippet="Sunny, a high of 54."
                ),
                SearchHit(title="Radar", url="https://b.example", snippet="word " * 80),
                SearchHit(title="Only a title", url="https://c.example", snippet=""),
                SearchHit(title="Fourth", url="https://d.example", snippet="never said"),
            ],
            answers=("54 degrees",),
        )


NOW = datetime(2026, 12, 22, 15, 0, tzinfo=UTC)
SUB = "5b1f0000-0000-4000-8000-000000000001"


class _Locations:
    def __init__(self) -> None:
        self.fix: FixPoint | None = FixPoint(
            captured_at=NOW - timedelta(seconds=40),
            latitude=35.78,
            longitude=-78.64,
            accuracy_m=8.0,
            battery_pct=80,
            velocity_mps=20.0,
            course_deg=50.0,
            altitude_m=100.0,
        )
        self.place: LatestPlace | None = None
        self.near = [NearbyPlace(place_entity_id="p1", name="Costco", distance_m=1300.0)]
        self.ctxs: list[SessionContext] = []

    async def device_activity(self, ctx: SessionContext) -> dict[str, Any]:
        return {}

    async def nearest_fix(
        self, ctx: SessionContext, *, subject_id: str, at: datetime, max_gap_seconds: float
    ) -> NearestFix | None:
        self.ctxs.append(ctx)
        assert subject_id == SUB and max_gap_seconds == lookups.FIX_DAY_S
        return None if self.fix is None else NearestFix(fix=self.fix, gap_seconds=40.0)

    async def latest_place(self, ctx: SessionContext, *, subject_id: str) -> LatestPlace | None:
        return self.place

    async def nearby(self, ctx: SessionContext, **kw: Any) -> list[NearbyPlace]:
        assert kw["subject_id"] == SUB
        return self.near


class _Devices:
    def __init__(self) -> None:
        self.subs = [SUB]

    async def owner_device_subjects(self, ctx: SessionContext) -> list[str]:
        return self.subs


class _Geo:
    def nearest(self, lat: float, lon: float) -> CityHit | None:
        return CityHit(
            name="Raleigh", region="North Carolina", country="United States", distance_m=4000.0
        )


@pytest.fixture
def looks(world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    world.web = _Web()
    world.locations = _Locations()
    world.devices = _Devices()
    world.app.state.searxng = world.web
    world.app.state.location_repo = world.locations
    world.app.state.device_repo = world.devices
    world.app.state.city_geocoder = _Geo()
    world.app.state.location_app_source = FakeAppSource()
    real = lookups.where

    async def at_now(*a: Any, **kw: Any) -> lookups.Found:
        return await real(*a, now=NOW)

    monkeypatch.setattr(lookups, "where", at_now)
    return world


@pytest.mark.parametrize("route", ["web", "where"])
@pytest.mark.parametrize(
    ("who", "status"),
    [
        ({"persona": PID, "phone": "x"}, 401),
        ({"persona": PID, "phone": OTHER}, 403),
        ({"persona": "not-a-uuid", "phone": PHONE}, 403),
    ],
)
def test_a_lookup_is_behind_the_same_gate_as_the_notes(
    looks: SimpleNamespace, route: str, who: dict[str, str], status: int
) -> None:
    r = looks.client.post(f"/internal/growbot/brain/{route}", json={**who, "q": "x"})
    assert r.status_code == status
    assert looks.web.asked == [] and looks.locations.ctxs == [] and looks.log.rows == []


def test_a_web_search_answers_in_a_few_short_lines(looks: SimpleNamespace) -> None:
    r = looks.client.post("/internal/growbot/brain/web", json={**WHO, "q": "  weather  today "})
    assert r.status_code == 200
    assert looks.web.asked == [("weather today", lookups.WEB_HITS + 2)]
    got = r.json()
    lines = got["text"].split("\n")
    assert got["n"] == 4 == len(lines)
    assert lines[0] == "- 54 degrees"
    assert lines[1] == "- (Forecast) Sunny, a high of 54."
    assert lines[2].startswith("- (Radar) word") and lines[2].endswith("…")
    assert lines[3] == "- (Only a title) Only a title"
    assert looks.locations.ctxs == []
    _settle()
    [row] = looks.log.rows
    assert (row.kind, row.ok, row.model) == ("brain", True, "web")
    assert row.request == {"asked": "weather today"}


def test_near_me_is_asked_about_the_owners_town_and_never_a_street(looks: SimpleNamespace) -> None:
    # The route reads the clock itself: a fix from just now is fresh enough to name the town.
    assert looks.locations.fix is not None
    looks.locations.fix = replace(looks.locations.fix, captured_at=datetime.now(UTC))
    r = looks.client.post("/internal/growbot/brain/web", json={**WHO, "q": "coffee near me"})
    assert r.status_code == 200
    assert looks.web.asked[-1][0] == "coffee near Raleigh, North Carolina, United States"
    [ctx] = looks.locations.ctxs
    assert ctx.principal_id == OWNER_ID
    looks.locations.fix = None
    looks.client.post("/internal/growbot/brain/web", json={**WHO, "q": "gas nearby"})
    assert looks.web.asked[-1][0] == "gas nearby"


def test_a_web_search_that_fails_is_empty_or_floods(looks: SimpleNamespace) -> None:
    assert looks.client.post("/internal/growbot/brain/web", json=WHO).status_code == 400
    looks.web.fail = True
    assert (
        looks.client.post("/internal/growbot/brain/web", json={**WHO, "q": "x"}).status_code == 503
    )
    looks.web.fail = False
    del looks.app.state.searxng
    assert (
        looks.client.post("/internal/growbot/brain/web", json={**WHO, "q": "x"}).status_code == 503
    )
    looks.app.state.searxng = looks.web
    looks.app.state.growbot_brain_web = {}
    codes = [
        looks.client.post("/internal/growbot/brain/web", json={**WHO, "q": f"q{i}"}).status_code
        for i in range(_web_most() + 1)
    ]
    assert codes[-1] == 429 and set(codes[:-1]) == {200}


def _web_most() -> int:
    return growbot_brain.WEB_WINDOWS[0][1]


def test_where_says_the_town_speed_and_heading_in_names_and_miles(looks: SimpleNamespace) -> None:
    r = looks.client.post("/internal/growbot/brain/where", json=WHO)
    assert r.status_code == 200
    text = r.json()["text"]
    assert text.split("\n") == [
        "- in or near Raleigh, North Carolina, United States (2.5 miles from its center)",
        "- moving at about 45 mph heading northeast",
        "- about 328 feet up",
        "- Costco is 0.8 miles away",
        "- their phone last reported this 1 minute ago",
    ]
    assert "35.7" not in text and "78.6" not in text
    _settle()
    [row] = looks.log.rows
    assert (row.kind, row.model, row.request) == ("brain", "where", {"asked": ""})


def test_a_paused_switch_keeps_dave_from_saying_where_or_which_town(
    looks: SimpleNamespace,
) -> None:
    now = datetime.now(UTC)
    paused = Sharing("paused", now + timedelta(hours=1), now, last_pause_from=now)
    looks.app.state.location_app_source = FakeAppSource(state=paused)
    text = looks.client.post("/internal/growbot/brain/where", json=WHO).json()["text"]
    assert "paused or turned off" in text and "Raleigh" not in text
    # Nor does a "near me" search carry the town.
    looks.client.post("/internal/growbot/brain/web", json={**WHO, "q": "pizza near me"})
    assert all("Raleigh" not in q for q, _ in looks.web.asked)
    # A switch that can't be read counts as not on.
    del looks.app.state.location_app_source
    text = looks.client.post("/internal/growbot/brain/where", json=WHO).json()["text"]
    assert "paused or turned off" in text


def test_where_with_no_phone_or_no_fix_finds_nothing(looks: SimpleNamespace) -> None:
    looks.locations.fix = None
    assert looks.client.post("/internal/growbot/brain/where", json=WHO).json() == {
        "n": 0,
        "text": "",
    }
    looks.devices.subs = []
    assert looks.client.post("/internal/growbot/brain/where", json=WHO).json() == {
        "n": 0,
        "text": "",
    }


def test_where_fails_as_busy_and_logs_why(looks: SimpleNamespace) -> None:
    async def boom(ctx: SessionContext) -> list[str]:
        raise RuntimeError("db down")

    looks.devices.owner_device_subjects = boom
    assert looks.client.post("/internal/growbot/brain/where", json=WHO).status_code == 503
    _settle()
    assert looks.log.rows[-1].error == "RuntimeError"


def _fix(age_s: float, mps: float | None, course: float | None = None) -> FixPoint:
    return FixPoint(
        captured_at=NOW - timedelta(seconds=age_s),
        latitude=1.0,
        longitude=2.0,
        accuracy_m=None,
        battery_pct=None,
        velocity_mps=mps,
        course_deg=course,
    )


def test_where_at_a_saved_place_standing_still() -> None:
    place = LatestPlace(place_entity_id="p0", place_name="Home", since=None)
    near = [
        NearbyPlace(place_entity_id="p0", name="Home", distance_m=5.0),
        NearbyPlace(place_entity_id="p2", name="Gym", distance_m=100.0),
    ]
    town = CityHit(name="Cary", region="North Carolina", country="United States", distance_m=300.0)
    got = lookups.where_lines(_fix(30, 0.4), place, town, near, now=NOW)
    assert got.text.split("\n") == [
        "- at Home",
        "- in or near Cary, North Carolina, United States",
        "- not moving",
        "- Gym is right here",
        "- their phone last reported this just now",
    ]


def test_a_stale_fix_is_where_they_were_with_no_speed() -> None:
    town = CityHit(name="Cary", region="North Carolina", country="United States", distance_m=300.0)
    place = LatestPlace(place_entity_id="p0", place_name="Home", since=None)
    near = [NearbyPlace(place_entity_id="p2", name="Gym", distance_m=100.0)]
    got = lookups.where_lines(_fix(3 * 3600, 30.0, 90.0), place, town, near, now=NOW)
    assert got.text.split("\n") == [
        "- was last in or near Cary, North Carolina, United States",
        "- their phone last reported this 3 hours ago",
    ]


@pytest.mark.parametrize(
    ("deg", "way"), [(0, "north"), (359, "north"), (44, "northeast"), (180, "south"), (292, "west")]
)
def test_compass_points(deg: float, way: str) -> None:
    assert lookups.compass(deg) == way


def test_moving_with_no_course_says_only_the_speed() -> None:
    got = lookups.where_lines(_fix(10, 10.0), None, None, [], now=NOW)
    assert "- moving at about 22 mph" in got.text.split("\n")
    # -1 is a phone's "no course" / "no speed", never north or standing still.
    got = lookups.where_lines(_fix(10, 10.0, -1.0), None, None, [], now=NOW)
    assert "- moving at about 22 mph" in got.text.split("\n")
    got = lookups.where_lines(_fix(10, -1.0, -1.0), None, None, [], now=NOW)
    assert got.text.split("\n") == ["- their phone last reported this just now"]


def test_the_device_heard_from_last_is_the_one_asked_about() -> None:
    older, newer = _fix(600, 0.0), _fix(60, 0.0)

    class Two:
        async def owner_device_subjects(self, ctx: SessionContext) -> list[str]:
            return ["a", "b", "c"]

    class Fixes:
        async def nearest_fix(self, ctx: SessionContext, *, subject_id: str, **kw: Any) -> Any:
            got = {"a": older, "b": newer}.get(subject_id)
            return None if got is None else NearestFix(fix=got, gap_seconds=0.0)

    ctx = SessionContext(principal_id=OWNER_ID, principal_kind="owner")
    got = asyncio.run(lookups.latest_fix(Fixes(), Two(), ctx, now=NOW))  # type: ignore[arg-type]
    assert got == ("b", newer)


def test_near_me_leaves_other_searches_alone() -> None:
    assert lookups.near_me("pizza around here", "Cary") == "pizza near Cary"
    assert lookups.near_me("who won the game", "Cary") == "who won the game"
    assert lookups.near_me("pizza near me", None) == "pizza near me"
    assert lookups.ago(7200) == "2 hours ago" and lookups.miles(20000) == "12 miles"
