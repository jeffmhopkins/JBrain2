"""/api/themes: the owner's own themes and their chat backgrounds."""

import asyncio
from collections.abc import Iterator
from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jbrain.api.themes import get_theme_store
from jbrain.auth import service as auth_service
from jbrain.config import Settings
from jbrain.db.session import SessionContext
from jbrain.main import create_app
from jbrain.settings_store import THEMES_KEY
from jbrain.theme_backgrounds import BackgroundPainter
from jbrain.theme_store import COLOR_KEYS, MAX_THEMES
from tests.unit.fakes import FakeAuthRepo, FakeSettingsStore
from tests.unit.test_theme_backgrounds import FakeRenderer, FakeRows, _png

COLORS = {k: "#123456" for k in COLOR_KEYS}


def _theme(i: str = "a", **kw: Any) -> dict[str, Any]:
    return {"id": f"mine-{i}", "name": f"Theme {i}", "colors": dict(COLORS), **kw}


Box = tuple[TestClient, FakeSettingsStore]


@pytest.fixture
def client() -> Iterator[Box]:
    app: FastAPI = create_app(
        Settings(secure_cookies=False, database_url="postgresql+asyncpg://nobody@localhost:1/none")
    )
    with TestClient(app) as test_client:
        app.state.auth_repo = FakeAuthRepo()
        key = asyncio.run(auth_service.rotate_owner_key(app.state.auth_repo))
        resp = test_client.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
        assert resp.status_code == 204
        store = FakeSettingsStore()
        app.state.settings_store = store
        yield test_client, store


def test_no_themes_until_one_is_saved(client: Box) -> None:
    test_client, _ = client
    assert test_client.get("/api/themes").json() == {"themes": []}


def _put(test_client: TestClient, theme: dict[str, Any]) -> Any:
    body = {k: v for k, v in theme.items() if k != "id"}
    return test_client.put(f"/api/themes/{theme['id']}", json=body)


def test_put_adds_replaces_and_lowercases(client: Box) -> None:
    test_client, store = client
    resp = _put(
        test_client, _theme(colors={**COLORS, "bg": "#ABCDEF"}, name="  Kitchen   at night ")
    )
    assert resp.status_code == 200
    saved = resp.json()["themes"][0]
    assert saved["colors"]["bg"] == "#abcdef"
    assert saved["name"] == "Kitchen at night"
    _put(test_client, _theme("b"))
    _put(test_client, _theme("a", name="Renamed"))
    themes = test_client.get("/api/themes").json()["themes"]
    assert [(t["id"], t["name"]) for t in themes] == [("mine-a", "Renamed"), ("mine-b", "Theme b")]
    assert len(store.values[THEMES_KEY]) == 2  # type: ignore[arg-type]


def test_writes_touch_one_theme_so_two_phones_never_undo_each_other(client: Box) -> None:
    test_client, _ = client
    _put(test_client, _theme("a"))
    # Phone B adds one while phone A (which never saw it) deletes another: both survive.
    _put(test_client, _theme("b"))
    assert test_client.delete("/api/themes/mine-a").json()["themes"][0]["id"] == "mine-b"
    # Deleting what is already gone is fine: another phone got there first.
    assert test_client.delete("/api/themes/mine-a").status_code == 200


@pytest.mark.parametrize(
    "bad",
    [
        _theme(name="   "),
        _theme(name="x" * 41),
        _theme(colors={k: v for k, v in COLORS.items() if k != "violet"}),
        _theme(colors={**COLORS, "lanes": "#000000"}),
        _theme(colors={**COLORS, "bg": "red"}),
        _theme(colors={**COLORS, "bg": "#12345"}),
        {**_theme(), "extra": 1},
    ],
)
def test_put_refuses_a_bad_theme(client: Box, bad: dict[str, Any]) -> None:
    test_client, store = client
    assert _put(test_client, bad).status_code == 422
    assert THEMES_KEY not in store.values


@pytest.mark.parametrize("bad_id", ["dark", "mine-", "mine-UPPER", "mine-" + "a" * 25])
def test_an_id_must_be_an_own_theme_id(client: Box, bad_id: str) -> None:
    test_client, _ = client
    assert _put(test_client, _theme(id=bad_id)).status_code == 422
    assert test_client.delete(f"/api/themes/{bad_id}").status_code == 422


def test_put_refuses_one_past_the_cap(client: Box) -> None:
    test_client, store = client
    store.values[THEMES_KEY] = [_theme(str(i)) for i in range(MAX_THEMES)]
    assert _put(test_client, _theme("new")).status_code == 409
    assert _put(test_client, _theme("0", name="Still editable")).status_code == 200


def test_a_bad_stored_entry_drops_alone(client: Box) -> None:
    test_client, store = client
    store.values[THEMES_KEY] = [_theme("a"), {"id": "mine-x"}, "junk", _theme("a"), _theme("b")]
    assert [t["id"] for t in test_client.get("/api/themes").json()["themes"]] == [
        "mine-a",
        "mine-b",
    ]
    store.values[THEMES_KEY] = {"not": "a list"}
    assert test_client.get("/api/themes").json() == {"themes": []}


# ---- backgrounds ----


def _painter(app_client: TestClient, store: FakeSettingsStore, renderer: Any) -> Any:

    app = cast(FastAPI, app_client.app)
    themes = get_theme_store(cast(Any, type("R", (), {"app": app})()))
    rows = FakeRows()
    painter = BackgroundPainter(
        themes,
        lambda: store,
        lambda: renderer,
        rows,
        SessionContext(principal_id="worker", principal_kind="owner"),
    )
    app.state.theme_painter = painter
    return painter, rows


def test_background_settings_save_but_its_pictures_are_the_boxs(client: Box) -> None:
    test_client, store = client
    bg = {
        "dim": 40,
        "idea": "tide  pools",
        "count": 4,
        "nightly": True,
        "size": {"w": 1080, "h": 2400},
    }
    saved = _put(test_client, _theme(background=bg)).json()["themes"][0]["background"]
    assert saved["idea"] == "tide pools" and saved["images"] == [] and saved["next"] == 0
    for bad in (
        {**bg, "images": ["x"]},
        {**bg, "dim": 95},
        {**bg, "count": 11},
        {**bg, "size": {"w": 10, "h": 10}},
    ):
        assert _put(test_client, _theme(background=bad)).status_code == 422


def test_making_pictures_needs_an_image_model_and_the_theme(client: Box) -> None:
    test_client, store = client
    body = {"idea": "tide pools", "count": 2}
    app = cast(FastAPI, test_client.app)
    app.state.theme_painter = None
    assert test_client.post("/api/themes/mine-a/background/generate", json=body).status_code == 503
    _painter(test_client, store, None)
    _put(test_client, _theme())
    assert test_client.post("/api/themes/mine-a/background/generate", json=body).status_code == 409
    got = test_client.get("/api/themes/backgrounds/jobs").json()
    assert got == {"available": False, "jobs": []}


def test_making_pictures_starts_a_job_the_phone_can_follow(client: Box) -> None:
    test_client, store = client
    _painter(test_client, store, FakeRenderer())
    body = {"idea": "tide pools", "count": 2, "size": {"w": 1080, "h": 2400}}
    assert test_client.post("/api/themes/mine-a/background/generate", json=body).status_code == 404
    _put(test_client, _theme())
    resp = test_client.post("/api/themes/mine-a/background/generate", json=body)
    assert resp.status_code == 202
    [job] = resp.json()["jobs"]
    assert (job["theme_id"], job["count"], job["made"], job["nightly"]) == ("mine-a", 2, 0, False)
    busy = test_client.post("/api/themes/mine-a/background/generate", json=body)
    assert busy.status_code == 409 and "already" in busy.json()["detail"]
    files = {"file": ("x.png", _png(), "image/png")}
    url = "/api/themes/mine-gone/background/photo"
    assert test_client.post(url, files=files).status_code == 404
    for bad in ({**body, "count": 0}, {**body, "idea": ""}, {**body, "extra": 1}):
        assert (
            test_client.post("/api/themes/mine-a/background/generate", json=bad).status_code == 422
        )


def test_a_photo_is_sniffed_fitted_and_removable(client: Box) -> None:
    test_client, store = client
    _, rows = _painter(test_client, store, None)
    _put(test_client, _theme())
    url = "/api/themes/mine-a/background/photo"
    files = {"file": ("x.png", b"<html>not a photo</html>", "image/png")}
    assert test_client.post(url, files=files).status_code == 415
    files = {"file": ("x.png", _png(800, 600), "image/png")}
    assert test_client.post(url, params={"w": 5, "h": 5}, files=files).status_code == 422
    image_id = test_client.post(url, params={"w": 720, "h": 1600}, files=files).json()["id"]
    assert image_id in rows.rows
    pick = test_client.post("/api/themes/mine-a/background/pick", json={"session_id": "s1"})
    assert pick.json() == {"image_id": image_id}
    assert test_client.get("/api/themes/backgrounds/picks").json() == {"mine-a/s1": image_id}
    shuffled = test_client.post("/api/themes/mine-a/background/shuffle", json={"session_id": "s1"})
    assert shuffled.json() == {"image_id": image_id}  # a set of one has only it
    assert test_client.post("/api/themes/mine-a/background/shuffle", json={}).json() == {
        "image_id": image_id
    }
    stand_in = test_client.post("/api/themes/mine-a/background/stand-in", json={"view": "notes"})
    assert stand_in.json() == {"image_id": image_id}
    assert (
        test_client.post("/api/themes/mine-a/background/stand-in", json={"view": "x/y"}).status_code
        == 422
    )
    with_view = {"session_id": "s2", "view": "research"}
    assert test_client.post("/api/themes/mine-a/background/pick", json=with_view).json() == {
        "image_id": image_id
    }
    for bad in ({"session_id": "../x"}, {"showing": "../x"}, {"view": "Research!"}):
        url = "/api/themes/mine-a/background/shuffle"
        assert test_client.post(url, json=bad).status_code == 422
    gone = test_client.delete(f"/api/themes/mine-a/background/{image_id}")
    assert gone.status_code == 200 and gone.json()["themes"][0]["background"]["images"] == []
    assert image_id not in rows.rows
    assert test_client.delete("/api/themes/mine-a/background/nope").status_code == 422
    assert (
        test_client.post(
            "/api/themes/mine-a/background/pick", json={"session_id": "../x"}
        ).status_code
        == 422
    )


def test_removing_the_background_takes_its_pictures_and_picks(client: Box) -> None:
    test_client, store = client
    _, rows = _painter(test_client, store, None)
    _put(test_client, _theme(background={"dim": 40}))
    url = "/api/themes/mine-a/background/photo"
    image_id = test_client.post(url, files={"file": ("x.png", _png(), "image/png")}).json()["id"]
    test_client.post("/api/themes/mine-a/background/pick", json={"session_id": "s1"})
    resp = test_client.delete("/api/themes/mine-a/background")
    assert resp.status_code == 200 and resp.json()["themes"][0]["background"] is None
    assert image_id not in rows.rows
    assert test_client.get("/api/themes/backgrounds/picks").json() == {}
    # The phone's next save without a background leaves it gone.
    _put(test_client, _theme())
    assert test_client.get("/api/themes").json()["themes"][0]["background"] is None
    assert test_client.delete("/api/themes/mine-gone/background").status_code == 200


def test_a_series_is_shown_before_it_is_made_and_drawn_as_shown(client: Box) -> None:
    test_client, store = client
    painter, _ = _painter(test_client, store, FakeRenderer())
    url = "/api/themes/mine-a/background/series"
    assert test_client.get(url).status_code == 404
    _put(test_client, _theme())
    got = test_client.get(url, params={"count": 4, "vary": "color"}).json()["takes"]
    assert [t["label"] for t in got] == ["deep teal", "ember orange", "rose", "slate blue"]
    assert all(isinstance(t["hue"], int) for t in got)
    looks = test_client.get(url, params={"count": 2, "vary": "look"}).json()["takes"]
    assert [t["hue"] for t in looks] == [None, None]
    for bad in ({"count": 11}, {"vary": "mood"}, {"palette": "rainbow"}):
        assert test_client.get(url, params=bad).status_code == 422
    body = {"idea": "dunes", "count": 4, "vary": "color"}
    assert test_client.post("/api/themes/mine-a/background/generate", json=body).status_code == 202
    [job] = asyncio.run(painter.jobs())
    assert job.takes == [f"in {t['label']} tones" for t in got]


def test_a_pictures_idea_comes_back_for_making_more_like_it(client: Box) -> None:
    test_client, store = client
    painter, _ = _painter(test_client, store, FakeRenderer())
    _put(test_client, _theme(background={"dim": 40}))
    asyncio.run(painter.start("mine-a", "dunes at noon", 1, None, takes=["in rose tones"]))
    for job in asyncio.run(painter.jobs()):
        asyncio.run(painter._work(job))  # noqa: SLF001
    [made] = test_client.get("/api/themes").json()["themes"][0]["background"]["images"]
    assert test_client.get(f"/api/themes/mine-a/background/{made}/idea").json() == {
        "idea": "dunes at noon"
    }
    other = "00000000-0000-0000-0000-000000000099"
    assert test_client.get(f"/api/themes/mine-a/background/{other}/idea").status_code == 404


class _FakeLlm:
    def __init__(self, text: str | Exception) -> None:
        self.text = text
        self.calls: list[dict[str, Any]] = []

    async def complete(self, task: str, **kw: Any) -> Any:
        self.calls.append({"task": task, **kw})
        if isinstance(self.text, Exception):
            raise self.text
        return type("R", (), {"text": self.text})()


def test_ideas_are_suggested_from_the_themes_colors_and_earlier_ideas(client: Box) -> None:
    test_client, _store = client
    app = cast(FastAPI, test_client.app)
    url = "/api/themes/mine-a/background/ideas"
    assert test_client.post(url, json={}).status_code == 404
    _put(test_client, _theme(background={"idea": "tide pools"}))
    llm = _FakeLlm(
        '{"ideas": ["Low hills under a violet sky.", "Ocean swell, no boats", "Low hills '
        'under a violet sky"]}'
    )
    app.state.llm_router = llm
    got = test_client.post(url, json={"draft": "misty  ridge"})
    assert got.status_code == 200
    # Cleaned, a "no …" taken off, and a repeat dropped.
    assert got.json() == {"ideas": ["Low hills under a violet sky", "Ocean swell"]}
    [call] = llm.calls
    assert call["task"] == "theme.ideas"
    assert '"writing_now": "misty ridge"' in call["user_text"]
    assert "tide pools" in call["user_text"]
    for broken in ("not json", RuntimeError("model is off")):
        app.state.llm_router = _FakeLlm(broken)
        assert test_client.post(url, json={}).status_code == 503
    assert test_client.post(url, json={"draft": "x" * 301}).status_code == 422
