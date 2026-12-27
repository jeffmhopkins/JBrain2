"""Ops → Updates: the three switches and Update now (jbrain.box_updates), with the store and the
supervisor faked and GitHub's compare answered by a mock transport."""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from jbrain import box_updates
from jbrain.auth import service as auth_service
from jbrain.config import Settings
from jbrain.main import create_app
from jbrain.settings_store import (
    AUTO_UPDATE_SERVER_KEY,
    AUTO_UPDATE_SERVER_LAST_KEY,
    OWNER_TIMEZONE_KEY,
)
from tests.unit.fakes import FakeAuthRepo, FakeSettingsStore

_DB = "postgresql+asyncpg://nobody@localhost:1/none"
NOON = datetime(2026, 12, 24, 17, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _fresh_cache() -> Iterator[None]:
    box_updates._behind = None  # pyright: ignore[reportPrivateUsage]
    yield
    box_updates._behind = None  # pyright: ignore[reportPrivateUsage]


def _github(ahead: int | None, calls: list[str] | None = None) -> httpx.AsyncClient:
    def answer(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(str(request.url))
        if ahead is None:
            return httpx.Response(403, json={"message": "rate limited"})
        return httpx.Response(200, json={"ahead_by": ahead, "status": "behind"})

    return httpx.AsyncClient(transport=httpx.MockTransport(answer))


class _Supervisor:
    def __init__(self, status: int = 202, detail: str = "update already running") -> None:
        self.status = status
        self.detail = detail
        # What the updater's own status says: a 409 is an update under way only while it runs.
        self.state = "running"
        self.calls: list[str] = []

    def client(self) -> httpx.AsyncClient:
        def answer(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/update/status":
                return httpx.Response(200, json={"state": self.state})
            self.calls.append(f"{request.method} {request.url.path}")
            body = {"detail": self.detail} if self.status == 409 else {"updater": "u"}
            return httpx.Response(self.status, json=body)

        return httpx.AsyncClient(
            transport=httpx.MockTransport(answer), base_url="http://supervisor"
        )


def test_all_three_start_in_update_now() -> None:
    store: Any = FakeSettingsStore()
    assert asyncio.run(box_updates.auto(store, "server")) is True
    assert asyncio.run(box_updates.auto(store, "phone")) is True
    assert asyncio.run(box_updates.auto(store, "watch")) is True


def test_an_off_saved_under_the_old_meaning_leaves_nothing_out() -> None:
    # "Not by itself" was saved under these; it never meant "not in Update now".
    old: dict[str, object] = {
        "auto_update_server": False,
        "auto_update_watch": False,
        "app_updates_held": True,
    }
    store: Any = FakeSettingsStore(values=old)
    assert [asyncio.run(box_updates.auto(store, t)) for t in box_updates.TARGETS] == [True] * 3
    asyncio.run(box_updates.set_auto(store, None, "phone", False))  # type: ignore[arg-type]
    assert asyncio.run(box_updates.auto(store, "phone")) is False


def test_off_is_off_even_after_an_update_now() -> None:
    store: Any = FakeSettingsStore()
    asyncio.run(box_updates.want_apps(store, None, NOON))  # type: ignore[arg-type]
    assert asyncio.run(box_updates.held(store, "watch", NOON)) is False
    asyncio.run(box_updates.set_auto(store, None, "watch", False))  # type: ignore[arg-type]
    assert asyncio.run(box_updates.held(store, "watch", NOON + timedelta(hours=1))) is True


def test_with_on_meaning_by_itself_too_an_app_goes_unasked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(box_updates, "ON_MEANS_BY_ITSELF", True)
    store: Any = FakeSettingsStore()
    assert asyncio.run(box_updates.held(store, "watch", NOON)) is False


def test_an_app_installs_only_for_a_day_after_update_now() -> None:
    # Owner 2026-12-24: "Only when I tap Update now".
    store: Any = FakeSettingsStore()
    assert asyncio.run(box_updates.held(store, "watch", NOON)) is True
    asyncio.run(box_updates.want_apps(store, None, NOON))  # type: ignore[arg-type]
    assert asyncio.run(box_updates.held(store, "watch", NOON + timedelta(hours=23))) is False
    assert asyncio.run(box_updates.held(store, "watch", NOON + timedelta(hours=25))) is True
    # A clock set back is not a fresh Update now.
    assert asyncio.run(box_updates.held(store, "watch", NOON - timedelta(hours=1))) is True
    # And the box never updates itself.
    store.values[AUTO_UPDATE_SERVER_KEY] = True
    sup = _Supervisor()
    assert _tick(store, sup, 4, datetime(2026, 12, 24, 5, 5, tzinfo=UTC)) is False
    assert sup.calls == []


@pytest.mark.parametrize("stamp", [None, 7, "yesterday", "2026-12-24T17:00:00"])
def test_a_stamp_that_does_not_read_wants_nothing_or_reads_as_utc(stamp: object) -> None:
    assert box_updates.wanted_now(stamp, NOON) is (stamp == "2026-12-24T17:00:00")


def test_how_far_behind_main_is_asked_once_in_a_while() -> None:
    calls: list[str] = []

    async def go() -> list[int | None]:
        async with _github(6, calls) as gh:
            first = await box_updates.behind(gh, "abc", now=1000.0)
            again = await box_updates.behind(gh, "abc", now=1000.0 + 60)
            later = await box_updates.behind(gh, "abc", now=1000.0 + box_updates.BEHIND_TTL_S)
            unknown = await box_updates.behind(gh, "unknown", now=5000.0)
            return [first, again, later, unknown]

    assert asyncio.run(go()) == [6, 6, 6, None]
    assert calls == [box_updates.COMPARE.format(sha="abc")] * 2
    assert all(c.endswith("per_page=1") for c in calls)


def test_github_limiting_or_garbage_reads_as_not_known() -> None:
    async def go() -> int | None:
        async with _github(None) as gh:
            return await box_updates.behind(gh, "abc", now=1.0)

    assert asyncio.run(go()) is None
    assert box_updates.behind_from({"ahead_by": -1}) is None
    assert box_updates.behind_from([]) is None


def test_the_box_updates_itself_at_five_once_a_day_when_main_moved() -> None:
    five = datetime(2026, 12, 24, 5, 10)
    assert box_updates.due(five, None, 3)
    assert not box_updates.due(five, "2026-12-24", 3)
    assert box_updates.due(five, "2026-12-23", 3)
    assert not box_updates.due(five, None, 0)
    assert not box_updates.due(five, None, None)
    assert not box_updates.due(five.replace(hour=3), None, 3)


def _tick(store: Any, sup: _Supervisor, ahead: int | None, now: datetime) -> bool:
    async def go() -> bool:
        async with _github(ahead) as gh, sup.client() as client:
            return await box_updates.server_tick(store, gh, client, sha="abc", token="t", now=now)

    return asyncio.run(go())


@pytest.fixture
def by_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    """The nightly update is kept for a switch that means "by itself" too."""
    monkeypatch.setattr(box_updates, "ON_MEANS_BY_ITSELF", True)


@pytest.mark.usefixtures("by_itself")
def test_the_nightly_update_runs_only_with_its_switch_on() -> None:
    five_am_ny = datetime(2026, 12, 24, 10, 5, tzinfo=UTC)
    store: Any = FakeSettingsStore(
        values={OWNER_TIMEZONE_KEY: "America/New_York", AUTO_UPDATE_SERVER_KEY: False}
    )
    sup = _Supervisor()
    assert _tick(store, sup, 4, five_am_ny) is False
    store.values[AUTO_UPDATE_SERVER_KEY] = True
    assert _tick(store, sup, 4, five_am_ny) is True
    assert store.values[AUTO_UPDATE_SERVER_LAST_KEY] == "2026-12-24"
    # The restart it caused wakes inside the same hour: not again.
    assert _tick(store, sup, 4, five_am_ny + timedelta(minutes=20)) is False
    # Not in the hour, or nothing new.
    assert _tick(store, sup, 4, five_am_ny + timedelta(hours=1, days=1)) is False
    box_updates._behind = None  # pyright: ignore[reportPrivateUsage]
    assert _tick(store, sup, 0, five_am_ny + timedelta(days=1)) is False
    assert sup.calls == ["POST /update"]


@pytest.mark.usefixtures("by_itself")
def test_a_nightly_update_refused_for_now_is_tried_again_in_the_hour() -> None:
    five_am_ny = datetime(2026, 12, 24, 10, 5, tzinfo=UTC)
    store: Any = FakeSettingsStore(
        values={OWNER_TIMEZONE_KEY: "America/New_York", AUTO_UPDATE_SERVER_KEY: True}
    )
    sup = _Supervisor(409, "a disk cleanup is running; try again shortly")
    assert _tick(store, sup, 4, five_am_ny) is False
    assert store.values[AUTO_UPDATE_SERVER_LAST_KEY] is None
    sup.status = 202
    assert _tick(store, sup, 4, five_am_ny + timedelta(minutes=10)) is True
    # One already under way counts as today's.
    store.values[AUTO_UPDATE_SERVER_LAST_KEY] = None
    sup.status, sup.detail = 409, "update already running"
    assert _tick(store, sup, 4, five_am_ny + timedelta(minutes=20)) is False
    assert store.values[AUTO_UPDATE_SERVER_LAST_KEY] == "2026-12-24"
    # The same words for another one-shot (a rebuild, an export): not an update, so tried again.
    store.values[AUTO_UPDATE_SERVER_LAST_KEY] = None
    sup.state = "exited"
    assert _tick(store, sup, 4, five_am_ny + timedelta(minutes=30)) is False
    assert store.values[AUTO_UPDATE_SERVER_LAST_KEY] is None


def test_a_refusal_reads_whatever_its_body_is() -> None:
    assert box_updates.refusal(httpx.Response(409, json={"detail": "busy now"})) == "busy now"
    assert box_updates.refusal(httpx.Response(409, text="<html>")) == "the box is busy"
    assert box_updates.refusal(httpx.Response(409, json=["x"])) == "the box is busy"
    assert box_updates.refusal(httpx.Response(409, json={"detail": ""})) == "the box is busy"


def test_each_app_s_version_is_kept_when_it_changes() -> None:
    store: Any = FakeSettingsStore()
    assert asyncio.run(box_updates.seen_version(store, "watch")) is None
    asyncio.run(box_updates.saw_version(store, "watch", 159, NOON))
    asyncio.run(box_updates.saw_version(store, "phone", 150, NOON))
    first = dict(store.values)
    asyncio.run(box_updates.saw_version(store, "watch", 159, NOON + timedelta(hours=1)))
    assert store.values == first
    asyncio.run(box_updates.saw_version(store, "watch", 163, NOON))
    assert asyncio.run(box_updates.seen_version(store, "watch")) == 163
    assert asyncio.run(box_updates.seen_version(store, "phone")) == 150


@pytest.fixture
def client() -> Iterator[tuple[TestClient, FakeSettingsStore, _Supervisor]]:
    app = create_app(Settings(secure_cookies=False, database_url=_DB, git_sha="unknown"))
    repo, store, sup = FakeAuthRepo(), FakeSettingsStore(), _Supervisor()
    with TestClient(app) as c:
        app.state.auth_repo = repo
        app.state.settings_store = store
        app.state.supervisor_client = sup.client()
        key = asyncio.run(auth_service.rotate_owner_key(repo))
        assert c.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
        yield c, store, sup


def test_the_card_reads_and_flips_each_switch(
    client: tuple[TestClient, FakeSettingsStore, _Supervisor], tmp_path: Any
) -> None:
    c, store, _ = client
    settings = c.app.state.settings  # type: ignore[attr-defined]
    settings.owner_keys_dir, settings.owner_site_dir = str(tmp_path / "k"), str(tmp_path / "s")
    got = c.get("/api/ops/updates").json()
    assert got == {
        "server": {
            "sha": "unknown",
            "describe": "unknown",
            "built": "unknown",
            "behind": None,
            "auto": True,
        },
        "phone": {"version": None, "running": None, "auto": True},
        "watch": {"version": None, "running": None, "auto": True},
        "keyboard": {"version": None, "running": None, "auto": True},
        "wanted": False,
    }
    # The phone's own check says what it runs.
    c.get("/api/owner-devices/app?have=150")
    assert c.get("/api/ops/updates").json()["phone"]["running"] == 150
    assert c.put("/api/ops/updates/auto", json={"target": "server", "on": False}).status_code == 200
    assert c.put("/api/ops/updates/auto", json={"target": "watch", "on": False}).status_code == 200
    assert c.put("/api/ops/updates/auto", json={"target": "box", "on": True}).status_code == 422
    got = c.get("/api/ops/updates").json()
    assert (got["server"]["auto"], got["phone"]["auto"], got["watch"]["auto"]) == (
        False,
        True,
        False,
    )
    # The keyboard has no switch of its own: the phone app installs it, so it goes with the phone's.
    got = c.put("/api/ops/updates/auto", json={"target": "keyboard", "on": False})
    assert got.status_code == 422
    assert c.put("/api/ops/updates/auto", json={"target": "phone", "on": False}).status_code == 200
    assert c.get("/api/ops/updates").json()["keyboard"]["auto"] is False


def test_update_now_starts_the_box_and_wants_the_apps(
    client: tuple[TestClient, FakeSettingsStore, _Supervisor], tmp_path: Any
) -> None:
    c, _, sup = client
    settings = c.app.state.settings  # type: ignore[attr-defined]
    settings.owner_keys_dir, settings.owner_site_dir = str(tmp_path / "k"), str(tmp_path / "s")
    c.put("/api/ops/updates/auto", json={"target": "server", "on": True})
    got = c.post("/api/ops/updates/now")
    assert (got.status_code, got.json()) == (202, {"server": "started"})
    assert sup.calls == ["POST /update"]
    assert c.get("/api/ops/updates").json()["wanted"] is True
    # One already running is joined, not refused.
    sup.status = 409
    assert c.post("/api/ops/updates/now").json() == {"server": "running"}
    sup.status = 500
    assert c.post("/api/ops/updates/now").status_code == 502


def test_update_now_leaves_a_server_switched_off_alone(
    client: tuple[TestClient, FakeSettingsStore, _Supervisor], tmp_path: Any
) -> None:
    c, _, sup = client
    settings = c.app.state.settings  # type: ignore[attr-defined]
    settings.owner_keys_dir, settings.owner_site_dir = str(tmp_path / "k"), str(tmp_path / "s")
    c.put("/api/ops/updates/auto", json={"target": "server", "on": False})
    got = c.post("/api/ops/updates/now")
    assert (got.status_code, got.json()) == (202, {"server": "off"})
    assert sup.calls == []


def test_update_now_leaves_a_box_on_the_latest_main_alone(
    client: tuple[TestClient, FakeSettingsStore, _Supervisor],
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    c, _, sup = client
    settings = c.app.state.settings  # type: ignore[attr-defined]
    settings.owner_keys_dir, settings.owner_site_dir = str(tmp_path / "k"), str(tmp_path / "s")
    c.put("/api/ops/updates/auto", json={"target": "server", "on": True})
    asked: list[bool] = []
    count: list[int | None] = [0]

    async def behind(_gh: Any, _sha: str, *, now: float, fresh: bool = False) -> int | None:
        asked.append(fresh)
        return count[0]

    waiting: list[bool] = [False]

    async def app_build_waiting(_gh: Any, _files: Any, _build: Any) -> bool:
        return waiting[0]

    monkeypatch.setattr(box_updates, "behind", behind)
    monkeypatch.setattr(box_updates, "app_build_waiting", app_build_waiting)
    got = c.post("/api/ops/updates/now")
    # Asked afresh at the tap, nothing started, and the apps still told to look.
    assert (got.status_code, got.json()) == (202, {"server": "current"})
    assert (asked, sup.calls) == ([True], [])
    assert c.get("/api/ops/updates").json()["wanted"] is True
    # An app build the box hasn't signed yet: only its update signs one, so it runs.
    waiting[0] = True
    assert c.post("/api/ops/updates/now").json() == {"server": "started"}
    waiting[0] = False
    # Main has moved, or GitHub can't say: the box updates.
    for n in (3, None):
        count[0] = n
        assert c.post("/api/ops/updates/now").json() == {"server": "started"}
    assert sup.calls == ["POST /update"] * 3


def test_an_app_build_waits_on_the_release_until_the_box_signs_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jbrain.owner_tunnel import app_release

    kept: list[Any] = [None]
    monkeypatch.setattr(app_release, "signed_apk", lambda _f, _b=None: kept[0])
    answer: list[httpx.Response] = []

    async def run() -> bool:
        transport = httpx.MockTransport(lambda _r: answer[0])
        async with httpx.AsyncClient(transport=transport) as gh:
            files: Any = None
            return await box_updates.app_build_waiting(gh, files, app_release.PHONE)

    answer[:] = [httpx.Response(200, json={"version": 9, "sha256": "new"})]
    assert asyncio.run(run()) is True
    kept[0] = (type("R", (), {"unsigned": "new"})(), b"apk")
    assert asyncio.run(run()) is False
    # No such build on the release: nothing to sign. GitHub unsure or garbage: update.
    answer[:] = [httpx.Response(404)]
    assert asyncio.run(run()) is False
    for bad in (
        httpx.Response(503),
        httpx.Response(200, text="<html>"),
        httpx.Response(200, json=[1]),
    ):
        answer[:] = [bad]
        assert asyncio.run(run()) is True


def test_a_fresh_ask_skips_the_cached_count() -> None:
    async def run() -> tuple[int | None, int | None]:
        async with _github(6) as gh:
            await box_updates.behind(gh, "abc", now=1000.0)
        async with _github(0) as gh:
            cached = await box_updates.behind(gh, "abc", now=1001.0)
            fresh = await box_updates.behind(gh, "abc", now=1002.0, fresh=True)
        return cached, fresh

    assert asyncio.run(run()) == (6, 0)


def test_a_refused_update_now_says_why_and_wants_no_app(
    client: tuple[TestClient, FakeSettingsStore, _Supervisor], tmp_path: Any
) -> None:
    c, store, sup = client
    settings = c.app.state.settings  # type: ignore[attr-defined]
    settings.owner_keys_dir, settings.owner_site_dir = str(tmp_path / "k"), str(tmp_path / "s")
    c.put("/api/ops/updates/auto", json={"target": "server", "on": True})
    sup.status, sup.detail = 409, "a disk cleanup is running; try again shortly"
    got = c.post("/api/ops/updates/now")
    assert (got.status_code, got.json()["detail"]) == (409, sup.detail)
    # Another one-shot says the update words but the updater isn't running: refused, not joined.
    sup.detail, sup.state = "update already running", "exited"
    assert c.post("/api/ops/updates/now").status_code == 409
    sup.status = 500
    assert c.post("/api/ops/updates/now").status_code == 502
    assert c.get("/api/ops/updates").json()["wanted"] is False


def test_only_the_owner_reaches_it() -> None:
    app = create_app(Settings(secure_cookies=False, database_url=_DB))
    repo = FakeAuthRepo()
    with TestClient(app) as c:
        app.state.auth_repo = repo
        token, _ = asyncio.run(auth_service.mint_capability(repo, "claude", ttl_hours=1))
        bearer = {"Authorization": f"Bearer {token}"}
        # A debug token is not the owner: it neither reads nor flips these, nor updates.
        assert c.get("/api/ops/updates", headers=bearer).status_code in (401, 403)
        assert c.post("/api/ops/updates/now", headers=bearer).status_code in (401, 403)
        body = {"target": "server", "on": True}
        got = c.put("/api/ops/updates/auto", json=body, headers=bearer)
        assert got.status_code in (401, 403)
        assert c.get("/api/ops/updates").status_code == 401
        assert c.post("/api/ops/updates/now").status_code == 401
        assert (
            c.put("/api/ops/updates/auto", json={"target": "server", "on": True}).status_code == 401
        )
