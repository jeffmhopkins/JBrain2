"""Lending the language model's memory to a render the owner approved (image_gen/llm_lend.py):
the box is held before anything unloads, every resident model is unloaded, and however the
render ends the renderer is freed, the hold released and the reload asked for. The hold lapses
on its own, and while it stands residency refuses loads in words that say why."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterable
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from jbrain.api import images_render, music_render
from jbrain.image_gen import llm_lend
from jbrain.image_gen.llm_lend import HOLD_SPAN_S, LlmLender
from jbrain.llm.local_gateway import LocalGatewayError
from jbrain.llm.residency import ResidencyCoordinator, ResidencyError, ResidencyWiring
from jbrain.settings_store import RENDER_HOLD_NAME
from tests.unit.fakes import FakeLocalGateway, FakeSettingsStore


class _Residency:
    def __init__(self) -> None:
        self.given: list[str] = []
        self.calls = 0

    def give_back(self, served_names: Iterable[str]) -> None:
        self.given.extend(served_names)
        self.calls += 1


class _Keeper:
    def __init__(self) -> None:
        self.lost: list[str] = []

    def note_prefix_lost(self, served_model: str) -> None:
        self.lost.append(served_model)


class _Box:
    """The fakes a lender needs, with a shared log of what happened in which order."""

    def __init__(
        self, running: set[str], *, fail_unload: bool = False, beat_s: float = 3600.0
    ) -> None:
        self.log: list[str] = []
        self.gateway = FakeLocalGateway(running=running, fail_unload=fail_unload)
        self.residency = _Residency()
        self.keeper = _Keeper()
        self.holds: list[float | None] = []
        self.release_fails = False
        box = self
        real_unload = self.gateway.unload

        async def unload(served: str) -> None:
            box.log.append(f"unload {served}")
            await real_unload(served)

        self.gateway.unload = unload  # type: ignore[method-assign]
        self.lender = LlmLender(
            gateway=lambda: self.gateway,
            set_hold=self.set_hold,
            free_renderer=self.free_renderer,
            residency=lambda: self.residency,
            keeper=lambda: self.keeper,
            clock=lambda: 1000.0,
            beat_s=beat_s,
        )

    async def set_hold(self, until: float | None) -> None:
        if until is None and self.release_fails:
            raise RuntimeError("db down")
        self.log.append("hold" if until is not None else "release")
        self.holds.append(until)

    async def free_renderer(self) -> None:
        self.log.append("free renderer")


async def test_the_box_is_held_before_anything_unloads_and_given_back_after() -> None:
    box = _Box({"qwen", "vision"})
    async with box.lender.lend() as freed:
        box.log.append("render")
    assert freed == ["qwen", "vision"]
    assert box.log == [
        "hold",
        "unload qwen",
        "unload vision",
        "render",
        "free renderer",
        "release",
    ]
    assert box.holds == [1000.0 + HOLD_SPAN_S, None]
    assert box.residency.given == ["qwen", "vision"] and box.keeper.lost == ["qwen", "vision"]
    assert box.lender.active == 0


async def test_a_failed_render_still_gives_the_model_back() -> None:
    box = _Box({"qwen"})
    with pytest.raises(RuntimeError):
        async with box.lender.lend():
            raise RuntimeError("comfyui died")
    assert box.log[-2:] == ["free renderer", "release"]
    assert box.residency.given == ["qwen"] and box.keeper.lost == ["qwen"]


async def test_a_cancelled_render_still_gives_the_model_back() -> None:
    box = _Box({"qwen"})
    started = asyncio.Event()

    async def run() -> None:
        async with box.lender.lend():
            started.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(run())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    for _ in range(5):
        await asyncio.sleep(0)
    assert box.log[-2:] == ["free renderer", "release"]
    assert box.residency.given == ["qwen"]


async def test_a_timed_out_unload_that_went_through_is_still_given_back() -> None:
    """An unload can time out and still succeed: the census after it decides."""
    box = _Box({"qwen"})

    async def slow_but_done(served: str) -> None:
        box.gateway._running.discard(served)
        raise LocalGatewayError("timed out")

    box.gateway.unload = slow_but_done  # type: ignore[method-assign]
    async with box.lender.lend() as freed:
        pass
    assert freed == ["qwen"] and box.residency.given == ["qwen"]


async def test_a_model_claimed_before_the_unload_is_given_back_even_if_it_stayed() -> None:
    """Claimed up front, so a cancel mid-unload or a timed-out one still gives it back; a
    model that never left is skipped by the restore, so the claim costs nothing."""
    box = _Box({"qwen"}, fail_unload=True)
    async with box.lender.lend() as freed:
        pass
    assert freed == [] and box.residency.given == ["qwen"] and box.log[-1] == "release"


async def test_a_lend_that_starts_during_the_release_keeps_its_hold() -> None:
    box = _Box({"qwen"})
    entered = asyncio.Event()
    real = box.set_hold

    async def racing(until: float | None) -> None:
        await real(until)
        if until is None and not entered.is_set():
            entered.set()
            box.lender._active += 1  # noqa: SLF001 — a lend entering mid-release

    box.lender._set_hold = racing  # noqa: SLF001
    async with box.lender.lend():
        pass
    assert box.log[-2:] == ["release", "hold"] and box.residency.calls == 0


async def test_a_release_that_fails_still_gives_the_model_back() -> None:
    box = _Box({"qwen"})
    box.release_fails = True
    async with box.lender.lend():
        pass
    assert box.residency.given == ["qwen"]


async def test_two_lent_renders_share_one_hold_and_the_last_gives_back() -> None:
    """The first to end must not drop the hold under the second, which still renders."""
    box = _Box({"qwen"})
    first_in, second_in, first_go = asyncio.Event(), asyncio.Event(), asyncio.Event()
    second_go = asyncio.Event()

    async def first() -> None:
        async with box.lender.lend():
            first_in.set()
            await first_go.wait()

    async def second() -> None:
        await first_in.wait()
        async with box.lender.lend():
            second_in.set()
            await second_go.wait()

    a, b = asyncio.create_task(first()), asyncio.create_task(second())
    await second_in.wait()
    first_go.set()
    await a
    assert "release" not in box.log and box.residency.calls == 0
    second_go.set()
    await b
    assert box.log.count("release") == 1 and box.residency.given == ["qwen"]


async def test_the_heartbeat_keeps_the_hold_up_while_a_render_runs() -> None:
    box = _Box({"qwen"}, beat_s=0.01)
    async with box.lender.lend():
        await asyncio.sleep(0.05)
    assert box.log.count("hold") >= 3 and box.log[-1] == "release"


async def test_the_hold_lapses_on_its_own() -> None:
    store = FakeSettingsStore()
    await store.set_render_hold(None, time.time() + 60)
    assert await store.box_hold_names(None) == {RENDER_HOLD_NAME}
    assert await store.load_hold_names(None) == {RENDER_HOLD_NAME}
    await store.set_render_hold(None, time.time() - 1)
    assert await store.box_hold_names(None) == frozenset()
    await store.set_render_hold(None, None)
    assert await store.load_hold_names(None) == frozenset()


async def test_residency_refuses_a_load_during_the_render_and_says_why() -> None:
    async def held() -> frozenset[str]:
        return frozenset({RENDER_HOLD_NAME})

    coord = ResidencyCoordinator(
        FakeLocalGateway(running=set()),
        ResidencyWiring.inert(enabled=True, free_ram_fraction=0.05, hold_loader=held),
    )
    with pytest.raises(ResidencyError, match="render you approved"):
        await coord.ensure_room("qwen")


class _Render:
    def __init__(self, off: frozenset[str] = frozenset()) -> None:
        self.calls: list[str] = []
        self.off = off

    async def music_model(self, model: str | None) -> str:
        from jbrain.image_gen.render import RenderValidationError

        if model in self.off:
            raise RenderValidationError(f"{model} is switched off in Settings")
        return model or "ace-step-1.5-turbo"

    async def music(self, *_: object, **__: object) -> str:
        self.calls.append("music")
        return "track"

    async def free_now(self) -> None:
        self.calls.append("free_now")


def _request(gateway: FakeLocalGateway, store: FakeSettingsStore, render: _Render) -> Any:
    state = SimpleNamespace(
        image_render=render,
        settings_store=store,
        local_gateway=gateway,
        residency=_Residency(),
        warm_keeper=_Keeper(),
    )
    return SimpleNamespace(app=SimpleNamespace(state=state))


async def test_the_route_lends_only_when_the_owner_said_yes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    render, store, gw = _Render(), FakeSettingsStore(), FakeLocalGateway(running={"qwen"})
    request = _request(gw, store, render)
    monkeypatch.setattr(music_render, "_render", lambda _r: render)
    monkeypatch.setattr(music_render, "ctx_for", lambda _o: None)
    plain = music_render.GenerateMusicRequest(prompt="ambient", duration_s=180)
    assert await music_render._render_row(plain, object(), request, None) == "track"  # type: ignore[arg-type]
    assert gw.unloaded == [] and render.calls == ["music"]

    lent = music_render.GenerateMusicRequest(prompt="ambient", duration_s=180, free_llm=True)
    assert await music_render._render_row(lent, object(), request, None) == "track"  # type: ignore[arg-type]
    assert gw.unloaded == ["qwen"] and render.calls == ["music", "music", "free_now"]
    assert await store.box_hold_names(None) == frozenset()
    assert request.app.state.residency.given == ["qwen"]


class _ImageRender(_Render):
    def __init__(self) -> None:
        super().__init__()
        self.models: list[str | None] = []

    async def image_model(self, kind: str, model: str | None) -> object:
        return object()

    async def generate(self, *_: object, model: str | None = None, **__: object) -> object:
        self.calls.append("generate")
        self.models.append(model)
        return _row()

    async def edit(self, *_: object, model: str | None = None, **__: object) -> object:
        self.calls.append("edit")
        self.models.append(model)
        return _row()


def _row() -> object:
    return SimpleNamespace(
        id="i1",
        kind="generate",
        prompt="p",
        width=1,
        height=1,
        model="m",
        seed=1,
        created_at=datetime.now(UTC),
    )


async def test_the_image_route_lends_only_when_the_owner_said_yes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The HD picture's unload is the same lend as a long track's: plain renders never touch
    the language model, and the music and image launchers share one lender."""
    render, store, gw = _ImageRender(), FakeSettingsStore(), FakeLocalGateway(running={"qwen"})
    request = _request(gw, store, render)
    monkeypatch.setattr(images_render, "_render", lambda _r: render)
    monkeypatch.setattr(images_render, "ctx_for", lambda _o: None)
    plain = images_render.GenerateImageRequest(prompt="a fox", model="flux2-klein-9b")
    await images_render.generate_image(plain, object(), request)  # type: ignore[arg-type]
    assert gw.unloaded == [] and render.calls == ["generate"]
    assert render.models == ["flux2-klein-9b"]

    lent = images_render.GenerateImageRequest(prompt="a fox", model="flux2-klein-9b", free_llm=True)
    await images_render.generate_image(lent, object(), request)  # type: ignore[arg-type]
    assert gw.unloaded == ["qwen"] and render.calls == ["generate", "generate", "free_now"]
    assert await store.box_hold_names(None) == frozenset()
    assert request.app.state.residency.given == ["qwen"]
    assert request.app.state.llm_lender is llm_lend.app_lender(request.app.state)


def test_the_image_requests_take_the_wire_names() -> None:
    gen = images_render.GenerateImageRequest.model_validate(
        {"prompt": "x", "model": "flux2-klein-9b", "freeLlm": True}
    )
    edit = images_render.EditImageRequest.model_validate_json(
        '{"prompt": "x", "model": "flux2-klein-9b-edit", "freeLlm": true}'
    )
    assert gen.free_llm and gen.model == "flux2-klein-9b"
    assert edit.free_llm and edit.model == "flux2-klein-9b-edit"


async def test_a_bad_lent_image_request_is_refused_before_anything_unloads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A yes to unloading must not cost the language model for a render bound to 400."""
    from fastapi import HTTPException

    from jbrain.image_gen.render import RenderValidationError

    class _Picky(_ImageRender):
        async def image_model(self, kind: str, model: str | None) -> object:
            raise RenderValidationError(f"model {model!r} isn't an image {kind} model.")

    render, store, gw = _Picky(), FakeSettingsStore(), FakeLocalGateway(running={"qwen"})
    request = _request(gw, store, render)
    monkeypatch.setattr(images_render, "_render", lambda _r: render)
    monkeypatch.setattr(images_render, "ctx_for", lambda _o: None)
    body = images_render.GenerateImageRequest(prompt="a fox", model="nope", free_llm=True)
    with pytest.raises(HTTPException) as exc:
        await images_render.generate_image(body, object(), request)  # type: ignore[arg-type]
    assert exc.value.status_code == 400
    assert gw.unloaded == [] and render.calls == []


async def test_only_the_code_a_lend_wraps_counts_as_lent() -> None:
    """A render queued beside another render's lend is not lent: that lend's end gives the model
    back under it, so on Gufo it must be refused (`render.gufo_render_pause`)."""
    box = _Box({"qwen"})
    inside = asyncio.Event()
    leave = asyncio.Event()
    seen: dict[str, bool] = {}

    async def lent_render() -> None:
        async with box.lender.lend():
            seen["inside"] = llm_lend.lent_here()
            inside.set()
            await leave.wait()

    task = asyncio.create_task(lent_render())
    await inside.wait()
    # Another request on its own task, while the first lend is up: not lent.
    seen["beside"] = await asyncio.create_task(asyncio.to_thread(llm_lend.lent_here))
    seen["here"] = llm_lend.lent_here()
    leave.set()
    await task
    assert seen == {"inside": True, "beside": False, "here": False}
    assert llm_lend.lent_here() is False


@pytest.mark.usefixtures("yue2_probe_only")
async def test_a_probe_only_model_is_refused_before_the_language_model_is_lent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jbrain.image_gen.render import RenderValidationError

    render, store, gw = _Render(), FakeSettingsStore(), FakeLocalGateway(running={"qwen"})
    request = _request(gw, store, render)
    monkeypatch.setattr(music_render, "_render", lambda _r: render)
    monkeypatch.setattr(music_render, "ctx_for", lambda _o: None)
    body = music_render.GenerateMusicRequest(
        prompt="ambient", duration_s=None, model="yue2-3b", free_llm=True
    )
    with pytest.raises(RenderValidationError, match="isn't offered yet"):
        await music_render._render_row(body, object(), request, None)  # type: ignore[arg-type]
    assert gw.unloaded == [] and render.calls == []


async def test_a_model_switched_off_is_refused_before_the_language_model_is_lent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jbrain.image_gen.render import RenderValidationError

    render = _Render(off=frozenset({"ace-step-1.5-xl-turbo"}))
    store, gw = FakeSettingsStore(), FakeLocalGateway(running={"qwen"})
    request = _request(gw, store, render)
    monkeypatch.setattr(music_render, "_render", lambda _r: render)
    monkeypatch.setattr(music_render, "ctx_for", lambda _o: None)
    body = music_render.GenerateMusicRequest(
        prompt="ambient", duration_s=60, model="ace-step-1.5-xl-turbo", free_llm=True
    )
    with pytest.raises(RenderValidationError, match="switched off in Settings"):
        await music_render._render_row(body, object(), request, None)  # type: ignore[arg-type]
    assert gw.unloaded == [] and render.calls == []
