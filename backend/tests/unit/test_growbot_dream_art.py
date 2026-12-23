"""The creature's dream painter (growbot/dream_art.py) and its sidecar routes
(api/growbot_dream_art.py), against a fake render core and a fake persona repo: U2 of
docs/archive/GROWBOT_UPSTREAM_CATCHUP_PLAN.md."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from jbrain.api import growbot_dream_art
from jbrain.api.deps import current_debug_principal
from jbrain.api.internal_auth import require_growbot
from jbrain.auth.service import PrincipalInfo
from jbrain.growbot import dream_art
from jbrain.growbot.dream_art import Ask, DreamArt, Refused, build_prompt, core_aspect
from jbrain.growbot.personas import Pulled
from jbrain.image_gen.comfyui import ImageGenError
from jbrain.image_gen.render import (
    GEN_HD_MODEL,
    GEN_MODEL,
    ImageRenderService,
    ModelNotInstalledError,
    NoRoomError,
    RenderBusyError,
    RenderValidationError,
)

PNG = b"\x89PNG\r\n\x1a\nfake"
PERSONA = "0b7c2f4e-1a2b-4c3d-8e9f-0a1b2c3d4e5f"
PHONE = "phone-aaaaaaaaaaaaaaaa"


class _Render:
    """The render core as the painter uses it."""

    def __init__(self) -> None:
        self.has = True
        self.held = False
        self.calls: list[dict[str, Any]] = []
        self.warms = 0
        self.fail: BaseException | None = None
        self.sleep = 0.0
        self.warm_gate: asyncio.Event | None = None
        self.loaded = True
        # False: the owner keeps nothing warm, so a warm loads nothing.
        self.keeps = True
        # The klein a blank ask would get: the 4B unless the owner switched it off.
        self.model = GEN_MODEL

    def installed(self, model_id: str) -> bool:
        return self.has and model_id == self.model

    def resolved(self, kind: str, model: str | None = None) -> str | None:
        # As the core: a named model that is on but not here is refused, not swapped.
        if model is not None and model != self.model:
            return None
        return self.model if self.has else None

    def busy(self) -> bool:
        return self.held

    def is_warm(self, model_id: str) -> bool:
        return self.loaded and model_id == self.model

    async def warm(self, model: str | None = None) -> bool:
        self.warms += 1
        if self.warm_gate is not None:
            await self.warm_gate.wait()
        self.loaded = self.keeps
        return self.keeps

    async def render_generate(self, **kw: Any) -> tuple[bytes, object, object]:
        self.calls.append(kw)
        if self.sleep:
            await asyncio.sleep(self.sleep)
        if self.fail is not None:
            raise self.fail
        return PNG, object(), object()


def _painter(render: _Render | None = None) -> tuple[DreamArt, _Render]:
    r = render or _Render()
    return DreamArt(cast(ImageRenderService, r)), r


# -- the prompt ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ratio", "want"),
    [
        ("21:9", "wide"),
        ("16:9", "wide"),
        ("3:2", "landscape"),
        ("4:3", "landscape"),
        ("1:1", "square"),
        ("3:4", "portrait"),
        ("2:3", "portrait"),
        ("9:16", "tall"),
        ("", "square"),
        ("0:5", "square"),
        ("wide", "square"),
    ],
)
def test_the_stages_aspect_maps_to_the_nearest_the_core_has(ratio: str, want: str) -> None:
    assert core_aspect(ratio) == want


def test_an_ask_is_trimmed_to_the_stages_own_caps() -> None:
    ask = Ask.of(
        beats=["x" * 500, " ", "b", "c", "d", "e"],
        picture="p" * 300,
        narration=["n" * 900] * 9,
        scene="s" * 300,
    )
    assert ask.beats == ("x" * dream_art.BEAT_MAX, "b", "c")
    assert len(ask.picture) == dream_art.BEAT_MAX and len(ask.scene) == dream_art.SCENE_MAX
    assert len(ask.narration) == dream_art.LINES_MAX
    assert all(len(n) == dream_art.LINE_MAX for n in ask.narration)
    assert Ask.of().empty() and not Ask.of(scene="a park").empty()


def test_a_grid_dream_is_one_tall_picture_of_four_panels_with_him_in_it() -> None:
    ask = Ask.of(beats=["me on a hill", "a kite in the sky", "rain on a window"])
    prompt, aspect = build_prompt(ask, face="ostrich", kid=True)
    assert aspect == "tall" and ask.grid
    assert "2 by 2 grid" in prompt
    assert "Top left panel: a small friendly ostrich robot" in prompt
    assert "Top right panel: a kite in the sky." in prompt
    # Three beats: the fourth cell, which the stage never shows, is a quiet background.
    assert "Bottom right panel: a quiet empty background" in prompt
    assert "No text, no letters" in prompt and "nothing frightening" in prompt


def test_a_grown_up_creature_gets_no_kid_line() -> None:
    four = Ask.of(beats=["a", "b", "c", "d"])
    prompt, _ = build_prompt(four, face="lantern", kid=False)
    assert "nothing frightening" not in prompt and "Bottom right panel: d." in prompt
    assert "quiet empty background" not in prompt


def test_one_picture_and_a_custom_templates_scene_keep_the_stages_aspect() -> None:
    prompt, aspect = build_prompt(
        Ask.of(picture="me under the stars", aspect="16:9"), face="nope", kid=False
    )
    assert aspect == "wide" and "lantern eyes under the stars" in prompt
    prompt, aspect = build_prompt(
        Ask.of(narration=["I flew.", "I landed."], scene="moon sky", aspect="3:4"),
        face="robot",
        kid=True,
    )
    assert aspect == "portrait"
    assert "little story: I flew. I landed." in prompt and "The scene: moon sky." in prompt
    prompt, _ = build_prompt(Ask.of(beats=["a boat"]), face="robot", kid=False)
    assert "A dream picture: a boat." in prompt
    prompt, _ = build_prompt(Ask.of(scene="a cave"), face="robot", kid=False)
    assert prompt.startswith("The scene: a cave.")


# -- painting --------------------------------------------------------------------------------


async def test_a_paint_renders_the_4b_at_small_with_a_bounded_lock_wait() -> None:
    painter, r = _painter()
    png = await painter.paint(Ask.of(beats=["a", "b", "c"]), face="ember", kid=True, budget_s=25)
    assert png == PNG
    call = r.calls[0]
    assert call["model"] == GEN_MODEL and call["resolution"] == "small"
    assert call["aspect"] == "tall"
    assert 0 < call["lock_wait_s"] <= dream_art.LOCK_WAIT_MAX_S
    assert dream_art.data_url(PNG).startswith("data:image/png;base64,")


async def test_a_paint_runs_on_the_hd_while_the_owner_has_the_4b_off() -> None:
    """The warm, the warm check and the render all name the klein the core would use, so a
    switched-off 4B neither reads as forever cold nor gets warmed for nothing."""
    painter, r = _painter()
    r.model = GEN_HD_MODEL
    png = await painter.paint(Ask.of(beats=["a"]), face="ember", kid=True, budget_s=25)
    assert png == PNG
    assert r.calls[0]["model"] == GEN_HD_MODEL
    assert r.warms == 0, "the HD was already warm"


async def test_a_paints_lock_wait_ends_before_its_budget_does() -> None:
    painter, r = _painter()
    await painter.paint(Ask.of(picture="a"), face="ember", kid=True, budget_s=10)
    assert r.calls[0]["lock_wait_s"] <= 10 - dream_art.PAINT_MIN_S
    painter, r = _painter()
    await painter.paint(Ask.of(picture="a"), face="ember", kid=True, budget_s=2)
    assert r.calls[0]["lock_wait_s"] == 0


async def test_a_paint_after_a_warm_is_busy_when_something_else_took_the_core() -> None:
    painter, r = _painter()
    r.warm_gate = asyncio.Event()
    assert painter.warm() == "started"
    await asyncio.sleep(0)
    paint = asyncio.create_task(
        painter.paint(Ask.of(picture="a"), face="ember", kid=True, budget_s=10)
    )
    await asyncio.sleep(0.01)
    r.held = True  # a song took the core the moment the warm let go
    r.warm_gate.set()
    with pytest.raises(Refused) as got:
        await paint
    assert got.value.why == "busy" and not r.calls


async def test_a_paint_with_no_painter_is_off() -> None:
    with pytest.raises(Refused) as no:
        await DreamArt(None).paint(Ask.of(picture="a"), face="ember", kid=True, budget_s=10)
    assert no.value.why == "off"
    painter, r = _painter()
    r.has = False
    with pytest.raises(Refused) as gone:
        await painter.paint(Ask.of(picture="a"), face="ember", kid=True, budget_s=10)
    assert gone.value.why == "off" and not r.calls
    assert not painter.on() and not DreamArt(None).on()


async def test_a_paint_while_another_render_holds_the_core_is_busy_at_once() -> None:
    painter, r = _painter()
    r.held = True
    with pytest.raises(Refused) as got:
        await painter.paint(Ask.of(picture="a"), face="ember", kid=True, budget_s=10)
    assert got.value.why == "busy" and not r.calls


@pytest.mark.parametrize(
    ("fail", "why"),
    [
        (RenderBusyError("x"), "busy"),
        (NoRoomError("x"), "no_room"),
        (ModelNotInstalledError("x"), "off"),
        # Every klein switched off since the painter last read the switches.
        (RenderValidationError("x"), "off"),
        (ImageGenError("x"), "broken"),
        (OSError("x"), "broken"),
    ],
)
async def test_each_failure_is_the_code_the_breaker_reads(fail: BaseException, why: str) -> None:
    painter, r = _painter()
    r.fail = fail
    with pytest.raises(Refused) as got:
        await painter.paint(Ask.of(picture="a"), face="ember", kid=True, budget_s=10)
    assert got.value.why == why


async def test_a_paint_past_its_budget_is_slow_and_cancelled() -> None:
    painter, r = _painter()
    r.sleep = 5
    with pytest.raises(Refused) as got:
        await painter.paint(Ask.of(picture="a"), face="ember", kid=True, budget_s=0.05)
    assert got.value.why == "slow"


async def test_a_cold_paint_loads_the_painter_as_a_warm_first() -> None:
    painter, r = _painter()
    r.loaded = False
    assert await painter.paint(Ask.of(picture="a"), face="ember", kid=True, budget_s=10) == PNG
    assert r.warms == 1 and len(r.calls) == 1
    # Warm now: the next paint loads nothing.
    await painter.paint(Ask.of(picture="b"), face="ember", kid=True, budget_s=10)
    assert r.warms == 1


async def test_a_cold_paint_out_of_time_is_cold_and_the_load_goes_on() -> None:
    painter, r = _painter()
    r.loaded = False
    r.warm_gate = asyncio.Event()
    with pytest.raises(Refused) as got:
        await painter.paint(Ask.of(picture="a"), face="ember", kid=True, budget_s=0.05)
    # Not "slow": the stage's breaker would count a load it can't see.
    assert got.value.why == "cold" and not r.calls
    warming = painter._warming
    assert warming is not None and not warming.done()
    r.warm_gate.set()
    await warming
    assert r.loaded
    assert await painter.paint(Ask.of(picture="b"), face="ember", kid=True, budget_s=10) == PNG
    assert r.warms == 1


async def test_a_cold_paint_waits_for_a_long_load_inside_its_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(dream_art, "LOCK_WAIT_MAX_S", 0.01)
    painter, r = _painter()
    r.loaded = False
    r.warm_gate = asyncio.Event()
    paint = asyncio.create_task(
        painter.paint(Ask.of(picture="a"), face="ember", kid=True, budget_s=60, later=True)
    )
    await asyncio.sleep(0.05)  # past any lock wait: the load is still this paint's
    r.warm_gate.set()
    assert await paint == PNG


async def test_a_paint_whose_warm_loaded_nothing_is_slow_not_cold() -> None:
    painter, r = _painter()
    r.loaded, r.keeps = False, False
    r.sleep = 5
    with pytest.raises(Refused) as got:
        await painter.paint(Ask.of(picture="a"), face="ember", kid=True, budget_s=0.05)
    # Its own load was cancelled with it, so nothing loads on for the next dream.
    assert got.value.why == "slow" and r.warms == 1


async def test_a_warm_starts_once_and_a_paint_waits_for_it() -> None:
    painter, r = _painter()
    r.warm_gate = asyncio.Event()
    assert painter.warm() == "started"
    assert painter.warm() == "started"  # the one in flight
    await asyncio.sleep(0)
    assert r.warms == 1
    # The warm holds the core: a paint now waits on it rather than calling it busy.
    r.held = True
    paint = asyncio.create_task(
        painter.paint(Ask.of(picture="a"), face="ember", kid=True, budget_s=10)
    )
    await asyncio.sleep(0.01)
    assert not r.calls
    r.held = False
    r.warm_gate.set()
    assert await paint == PNG


async def test_a_warm_is_busy_or_off_when_it_cannot_start() -> None:
    painter, r = _painter()
    r.held = True
    assert painter.warm() == "busy"
    r.held, r.has = False, False
    assert painter.warm() == "off"
    assert DreamArt(None).warm() == "off"
    assert r.warms == 0


@pytest.mark.parametrize("fail", [RenderBusyError("x"), NoRoomError("x"), RuntimeError("x")])
async def test_a_failed_warm_is_only_logged(fail: BaseException) -> None:
    class _Failing(_Render):
        async def warm(self, model: str | None = None) -> bool:
            raise fail

    painter, _ = _painter(_Failing())
    assert painter.warm() == "started"
    assert painter._warming is not None  # noqa: SLF001
    await painter._warming  # noqa: SLF001


# -- the sidecar's routes --------------------------------------------------------------------


class _Repo:
    def __init__(self) -> None:
        self.away: str | None = None
        self.prefs: dict[str, str] | None = {"gb_talk": "grownup"}
        self.pic: tuple[int, str] | None = None
        self.kept: list[tuple[int, str]] = []

    async def pull(self, ctx: object, pid: str, phone: str, with_soul: bool = True) -> Any:
        if self.away:
            return self.away
        return Pulled(1, {}, None, face="robot")

    async def phone_prefs(self, ctx: object, pid: str, phone: str) -> Any:
        return self.away or (1, self.prefs, False)

    async def keep_dream_pic(self, ctx: object, pid: str, phone: str, ld: int, png: str) -> Any:
        if self.away:
            return self.away
        self.kept.append((ld, png))
        return True

    async def dream_pic(self, ctx: object, pid: str, phone: str) -> Any:
        return self.away or self.pic


def _client(repo: _Repo, painter: DreamArt) -> TestClient:
    app = FastAPI()
    app.include_router(growbot_dream_art.internal_router, prefix="/internal")
    app.state.growbot_personas = repo
    app.state.growbot_dream_art = painter
    app.dependency_overrides[require_growbot] = lambda: None
    return TestClient(app)


WHO = {"persona": PERSONA, "phone": PHONE}


def test_the_routes_are_the_sidecars_alone() -> None:
    app = FastAPI()
    app.include_router(growbot_dream_art.internal_router, prefix="/internal")
    app.state.growbot_personas = _Repo()
    app.state.growbot_secrets = SimpleNamespace(read=lambda caller: b"the-token")
    c = TestClient(app)
    for path in ("dream-art/state", "dream-art", "dreampic", "dreampic/get"):
        for auth in ({}, {"Authorization": "Bearer nope"}, {"Authorization": "the-token"}):
            got = c.post(f"/internal/growbot/{path}", json=WHO, headers=auth)
            assert got.status_code == 401, (path, auth)
    ok = {"Authorization": "Bearer the-token"}
    assert c.post("/internal/growbot/dream-art/state", json=WHO, headers=ok).status_code == 200


def test_every_route_names_a_phone() -> None:
    c = _client(_Repo(), _painter()[0])
    bad = {"persona": PERSONA, "phone": "short"}
    for path, extra in (
        ("dream-art/state", {}),
        ("dream-art", {"picture": "a"}),
        ("dreampic", {"ld": 1, "png": "data:image/png;base64,AA"}),
        ("dreampic/get", {}),
    ):
        assert c.post(f"/internal/growbot/{path}", json={**bad, **extra}).status_code == 401


def test_the_state_says_whether_the_box_paints() -> None:
    painter, r = _painter()
    c = _client(_Repo(), painter)
    assert c.post("/internal/growbot/dream-art/state", json=WHO).json() == {"on": True}
    r.has = False
    assert c.post("/internal/growbot/dream-art/state", json=WHO).json() == {"on": False}
    app = FastAPI()
    app.include_router(growbot_dream_art.internal_router, prefix="/internal")
    app.dependency_overrides[require_growbot] = lambda: None
    got = TestClient(app).post("/internal/growbot/dream-art/state", json=WHO)
    assert got.json() == {"on": False}


def test_a_paint_answers_the_stages_shape() -> None:
    painter, r = _painter()
    c = _client(_Repo(), painter)
    body = {**WHO, "beats": ["me", "b", "c"], "budget_s": 20}
    got = c.post("/internal/growbot/dream-art", json=body)
    assert got.status_code == 200, got.text
    assert got.json() == {
        "dataUrl": dream_art.data_url(PNG),
        "model": GEN_MODEL,
        "usage": {"cost": 0},
    }
    # The persona's face, and its grown-up talk, shape the prompt.
    prompt = r.calls[0]["prompt"]
    assert "square screen face" in prompt and "nothing frightening" not in prompt


def test_a_paint_names_the_klein_it_ran_on() -> None:
    painter, r = _painter()
    r.model = GEN_HD_MODEL
    body = {**WHO, "beats": ["me", "b", "c"], "budget_s": 20}
    got = _client(_Repo(), painter).post("/internal/growbot/dream-art", json=body)
    assert got.status_code == 200 and got.json()["model"] == GEN_HD_MODEL


def test_a_kid_creature_or_one_with_no_settings_gets_the_kid_line() -> None:
    painter, r = _painter()
    repo = _Repo()
    repo.prefs = None
    c = _client(repo, painter)
    assert c.post("/internal/growbot/dream-art", json={**WHO, "picture": "a"}).status_code == 200
    assert "nothing frightening" in r.calls[0]["prompt"]


@pytest.mark.parametrize(
    ("fail", "status", "why"),
    [
        (RenderBusyError("x"), 503, "busy"),
        (NoRoomError("x"), 503, "no_room"),
        (ModelNotInstalledError("x"), 503, "off"),
        (ImageGenError("x"), 500, "broken"),
    ],
)
def test_a_paints_refusals_reach_the_sidecar(fail: BaseException, status: int, why: str) -> None:
    painter, r = _painter()
    r.fail = fail
    got = _client(_Repo(), painter).post(
        "/internal/growbot/dream-art", json={**WHO, "picture": "a"}
    )
    assert (got.status_code, got.json()["detail"]) == (status, why)


async def test_the_boxs_own_paint_has_a_longer_deadline_and_wait() -> None:
    painter, r = _painter()
    await painter.paint(Ask.of(picture="a"), face="ember", kid=True, budget_s=90, later=True)
    assert r.calls[0]["lock_wait_s"] == dream_art.LOCK_WAIT_LATER_MAX_S
    # A phone's paint is held to the stage's deadline whatever it asks.
    painter, r = _painter()
    await painter.paint(Ask.of(picture="a"), face="ember", kid=True, budget_s=90)
    assert r.calls[0]["lock_wait_s"] == dream_art.LOCK_WAIT_MAX_S


def test_only_the_boxs_own_paint_may_ask_past_the_stages_deadline() -> None:
    painter, r = _painter()
    c = _client(_Repo(), painter)
    phone = c.post("/internal/growbot/dream-art", json={**WHO, "picture": "a", "budget_s": 60})
    assert phone.status_code == 422
    body = {**WHO, "picture": "a", "budget_s": 90, "later": True}
    assert c.post("/internal/growbot/dream-art", json=body).status_code == 200
    body = {**WHO, "picture": "b", "budget_s": 91, "later": True}
    assert c.post("/internal/growbot/dream-art", json=body).status_code == 422
    assert len(r.calls) == 1


def test_a_slow_paint_is_a_504() -> None:
    painter, r = _painter()
    r.sleep = 5
    body = {**WHO, "picture": "a", "budget_s": 0.05}
    got = _client(_Repo(), painter).post("/internal/growbot/dream-art", json=body)
    assert (got.status_code, got.json()["detail"]) == (504, "slow")


def test_a_cold_paint_is_a_503_the_breaker_lets_pass() -> None:
    painter, r = _painter()
    r.loaded = False
    r.warm_gate = asyncio.Event()
    body = {**WHO, "picture": "a", "budget_s": 0.05}
    got = _client(_Repo(), painter).post("/internal/growbot/dream-art", json=body)
    assert (got.status_code, got.json()["detail"]) == (503, "cold")
    r.warm_gate.set()


def test_a_phone_that_does_not_hold_the_persona_gets_no_paint() -> None:
    painter, r = _painter()
    for away, status in (("moved", 409), ("gone", 404)):
        repo = _Repo()
        repo.away = away
        c = _client(repo, painter)
        for path, extra in (
            ("dream-art", {"picture": "a"}),
            ("dream-art", {"op": "warm"}),
            ("dreampic", {"ld": 1, "png": "data:image/png;base64,AA"}),
            ("dreampic/get", {}),
        ):
            got = c.post(f"/internal/growbot/{path}", json={**WHO, **extra})
            assert (got.status_code, got.json()["detail"]) == (status, away)
    assert not r.calls and r.warms == 0


def test_a_paint_whose_prefs_vanish_mid_call_is_away() -> None:
    class _Racing(_Repo):
        async def phone_prefs(self, ctx: object, pid: str, phone: str) -> Any:
            return "moved"

    got = _client(_Racing(), _painter()[0]).post(
        "/internal/growbot/dream-art", json={**WHO, "picture": "a"}
    )
    assert got.status_code == 409


def test_nothing_to_paint_and_oversized_asks_are_refused() -> None:
    c = _client(_Repo(), _painter()[0])
    assert c.post("/internal/growbot/dream-art", json=WHO).status_code == 400
    assert (
        c.post("/internal/growbot/dream-art", json={**WHO, "picture": "x" * 900}).status_code == 422
    )
    too_many = {**WHO, "beats": ["a"] * 20}
    assert c.post("/internal/growbot/dream-art", json=too_many).status_code == 422
    assert c.post("/internal/growbot/dream-art", json={**WHO, "op": "nope"}).status_code == 422


def test_a_warm_answers_at_once() -> None:
    painter, r = _painter()
    c = _client(_Repo(), painter)
    got = c.post("/internal/growbot/dream-art", json={**WHO, "op": "warm"})
    assert (got.status_code, got.json()) == (202, {"warm": "started"})
    r.held = True
    painter._warming = None  # noqa: SLF001
    painter._warmed.clear()  # noqa: SLF001
    got = c.post("/internal/growbot/dream-art", json={**WHO, "op": "warm"})
    assert (got.status_code, got.json()["detail"]) == (503, "busy")


def test_a_creatures_paints_and_warms_are_limited_on_the_box() -> None:
    now = [1000.0]
    r = _Render()
    painter = DreamArt(cast(ImageRenderService, r), clock=lambda: now[0])
    c = _client(_Repo(), painter)

    def paint() -> int:
        return c.post("/internal/growbot/dream-art", json={**WHO, "picture": "a"}).status_code

    assert paint() == 200
    assert paint() == 503  # too soon: a storybook, not a counted failure
    now[0] += dream_art.PAINT_EVERY_S
    assert paint() == 200
    assert len(r.calls) == 2
    warm = {**WHO, "op": "warm"}
    assert c.post("/internal/growbot/dream-art", json=warm).status_code == 202
    painter._warming = None  # noqa: SLF001
    assert c.post("/internal/growbot/dream-art", json=warm).status_code == 503
    now[0] += dream_art.WARM_EVERY_S
    assert c.post("/internal/growbot/dream-art", json=warm).status_code == 202
    # Another creature has its own allowance.
    assert painter.allow("someone-else", "paint")


def test_a_creature_paints_at_most_so_many_a_day() -> None:
    now = [0.0]
    painter = DreamArt(None, clock=lambda: now[0])
    for _ in range(dream_art.PAINTS_PER_DAY):
        assert painter.allow("p", "paint")
        now[0] += dream_art.PAINT_EVERY_S
    assert not painter.allow("p", "paint")


def test_the_kept_picture_is_a_png_data_url_within_its_cap() -> None:
    repo = _Repo()
    c = _client(repo, _painter()[0])
    ok = {**WHO, "ld": 7, "png": "data:image/png;base64,AAAA"}
    assert c.post("/internal/growbot/dreampic", json=ok).json() == {"kept": True}
    assert repo.kept == [(7, "data:image/png;base64,AAAA")]
    jpeg = {**ok, "png": "data:image/jpeg;base64,AAAA"}
    assert c.post("/internal/growbot/dreampic", json=jpeg).status_code == 400
    big = {**ok, "png": "data:image/png;base64," + "A" * growbot_dream_art.PIC_MAX}
    assert c.post("/internal/growbot/dreampic", json=big).status_code == 422
    assert c.post("/internal/growbot/dreampic", json={**ok, "ld": -1}).status_code == 422
    assert c.post("/internal/growbot/dreampic", json={**ok, "ld": 2**60}).status_code == 422
    # Only the whole value is a data URL: nothing after it can leave the <img> the page builds.
    for bad in (
        'data:image/png;base64,AA"><img src=x onerror=alert(1)>',
        "data:image/png;base64,",
        "data:image/png;base64,AA==\n",
    ):
        assert c.post("/internal/growbot/dreampic", json={**ok, "png": bad}).status_code == 400
    future = {**ok, "ld": int(time.time() * 1000) + 2 * 86_400_000}
    assert c.post("/internal/growbot/dreampic", json=future).status_code == 400
    assert len(repo.kept) == 1


def test_the_kept_picture_is_read_back() -> None:
    repo = _Repo()
    c = _client(repo, _painter()[0])
    assert c.post("/internal/growbot/dreampic/get", json=WHO).json() == {"ld": None, "png": None}
    repo.pic = (7, "data:image/png;base64,AAAA")
    got = c.post("/internal/growbot/dreampic/get", json=WHO).json()
    assert got == {"ld": 7, "png": "data:image/png;base64,AAAA"}


# -- the debug probe (plan U4) ---------------------------------------------------------------


def _debug(painter: DreamArt, *, allowed: bool = True) -> TestClient:
    app = FastAPI()
    app.include_router(growbot_dream_art.debug_router, prefix="/api")
    app.state.growbot_dream_art = painter

    def refuse() -> PrincipalInfo:
        raise HTTPException(status_code=401, detail="no")

    app.dependency_overrides[current_debug_principal] = (
        (lambda: PrincipalInfo(id="cap1", kind="capability_token", label="token"))
        if allowed
        else refuse
    )
    return TestClient(app)


def test_the_debug_probe_times_a_cold_and_a_warm_paint() -> None:
    painter, r = _painter()
    got = _debug(painter).post("/api/debug/growbot/dream-art", json={"resolution": "tiny"})
    assert got.status_code == 200, got.text
    out = got.json()
    assert out["grid"] is True and out["resolution"] == "tiny" and len(out["seconds"]) == 2
    assert out["dataUrl"] == dream_art.data_url(PNG)
    assert [c["resolution"] for c in r.calls] == ["tiny", "tiny"]
    assert r.calls[0]["aspect"] == "tall"
    # Outside the creature's limits: it paints again at once.
    once = {"twice": False, "beats": ["a kite"]}
    got = _debug(painter).post("/api/debug/growbot/dream-art", json=once).json()
    assert got["grid"] is False and len(got["seconds"]) == 1


def test_the_debug_probe_needs_a_token_and_says_why_it_could_not_paint() -> None:
    painter, r = _painter()
    assert _debug(painter, allowed=False).post("/api/debug/growbot/dream-art").status_code == 401
    r.fail = NoRoomError("x")
    got = _debug(painter).post("/api/debug/growbot/dream-art", json={})
    assert (got.status_code, got.json()["detail"]) == (503, "no_room")
    bad = _debug(painter).post("/api/debug/growbot/dream-art", json={"resolution": "hd"})
    assert bad.status_code == 422
    blank = _debug(painter).post("/api/debug/growbot/dream-art", json={"beats": [" "]})
    assert (blank.status_code, blank.json()["detail"]) == (422, "nothing to paint")
