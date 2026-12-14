"""Lending the language model's memory to a render the owner approved (image_gen/llm_lend.py):
the box is held before anything unloads, every resident model is unloaded, and however the
render ends the renderer is freed, the hold released and the reload asked for. The hold lapses
on its own, and while it stands residency refuses loads in words that say why."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterable
from types import SimpleNamespace
from typing import Any

import pytest

from jbrain.api import music_render
from jbrain.image_gen.llm_lend import HOLD_MARGIN_S, lend_llm_memory
from jbrain.llm.residency import ResidencyCoordinator, ResidencyError, ResidencyWiring
from jbrain.settings_store import RENDER_HOLD_NAME
from tests.unit.fakes import FakeLocalGateway, FakeSettingsStore


class _Residency:
    def __init__(self) -> None:
        self.evicted: list[str] = []
        self.restores = 0

    def note_evicted(self, served_names: Iterable[str]) -> None:
        self.evicted.extend(served_names)

    def schedule_restore(self) -> None:
        self.restores += 1


class _Keeper:
    def __init__(self) -> None:
        self.lost: list[str] = []

    def note_prefix_lost(self, served_model: str) -> None:
        self.lost.append(served_model)


class _Box:
    """The fakes one lend needs, with a shared log of what happened in which order."""

    def __init__(self, running: set[str], *, fail_unload: bool = False) -> None:
        self.log: list[str] = []
        self.gateway = FakeLocalGateway(running=running, fail_unload=fail_unload)
        self.residency = _Residency()
        self.keeper = _Keeper()
        self.holds: list[float | None] = []
        box = self

        real_unload = self.gateway.unload

        async def unload(served: str) -> None:
            box.log.append(f"unload {served}")
            await real_unload(served)

        self.gateway.unload = unload  # type: ignore[method-assign]

    async def set_hold(self, until: float | None) -> None:
        self.log.append("hold" if until is not None else "release")
        self.holds.append(until)

    async def free_renderer(self) -> None:
        self.log.append("free renderer")

    def lend(self, hold_s: float = 100.0) -> Any:
        return lend_llm_memory(
            gateway=self.gateway,
            set_hold=self.set_hold,
            free_renderer=self.free_renderer,
            residency=self.residency,
            keeper=self.keeper,
            hold_s=hold_s,
            clock=lambda: 1000.0,
        )


async def test_the_box_is_held_before_anything_unloads_and_given_back_after() -> None:
    box = _Box({"qwen", "vision"})
    async with box.lend(hold_s=300.0) as freed:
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
    assert box.holds == [1000.0 + 300.0 + HOLD_MARGIN_S, None]
    assert box.residency.evicted == ["qwen", "vision"] and box.residency.restores == 1
    assert box.keeper.lost == ["qwen", "vision"]


async def test_a_failed_render_still_reloads_the_model() -> None:
    box = _Box({"qwen"})
    with pytest.raises(RuntimeError):
        async with box.lend():
            raise RuntimeError("comfyui died")
    assert box.log[-2:] == ["free renderer", "release"]
    assert box.residency.restores == 1 and box.keeper.lost == ["qwen"]


async def test_a_cancelled_render_still_reloads_the_model() -> None:
    box = _Box({"qwen"})
    started = asyncio.Event()

    async def run() -> None:
        async with box.lend():
            started.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(run())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert box.log[-2:] == ["free renderer", "release"]
    assert box.residency.evicted == ["qwen"]


async def test_a_model_that_would_not_unload_is_not_reloaded_and_the_rest_go() -> None:
    box = _Box({"qwen"}, fail_unload=True)
    async with box.lend() as freed:
        pass
    assert freed == [] and box.residency.restores == 0 and box.log[-1] == "release"


async def test_a_release_that_fails_still_asks_for_the_reload() -> None:
    box = _Box({"qwen"})

    async def broken(until: float | None) -> None:
        if until is None:
            raise RuntimeError("db down")

    lend = lend_llm_memory(
        gateway=box.gateway,
        set_hold=broken,
        free_renderer=box.free_renderer,
        residency=box.residency,
        keeper=box.keeper,
        hold_s=10.0,
    )
    async with lend:
        pass
    assert box.residency.restores == 1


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
    with pytest.raises(ResidencyError, match="music render you approved"):
        await coord.ensure_room("qwen")


class _Render:
    def __init__(self) -> None:
        self.calls: list[str] = []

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
        settings=SimpleNamespace(comfyui_timeout=1800.0),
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
    assert request.app.state.residency.evicted == ["qwen"]
