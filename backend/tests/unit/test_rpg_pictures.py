"""Scene pictures (`rpg/pictures.py`): the prompt the image model is given, and the painter's
background render, its refusals, and the row it leaves (ready, or failed with why). The render
core, the store and the blob store are faked; no image model runs."""

from __future__ import annotations

import asyncio
import io
from dataclasses import dataclass, field
from typing import Any

import pytest
from PIL import Image

from jbrain.db.session import SessionContext
from jbrain.image_gen.comfyui import ImageGenError, ImageGenInterrupted
from jbrain.image_gen.render import GEN_MODEL, ModelNotInstalledError, NoRoomError
from jbrain.rpg import pictures
from jbrain.rpg.pictures import (
    STYLE,
    WORDS_MAX,
    PictureBusyError,
    PicturesUnavailableError,
    ScenePainter,
    picture_prompt,
)

CTX = SessionContext(principal_id="o1", principal_kind="owner")


def png(w: int = 64, h: int = 32) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (w, h), (30, 40, 80)).save(out, format="PNG")
    return out.getvalue()


@dataclass
class FakeRender:
    installed_: bool = True
    error: BaseException | None = None
    gate: asyncio.Event | None = None
    asked: list[dict[str, Any]] = field(default_factory=list)

    def installed(self, model_id: str) -> bool:
        assert model_id == GEN_MODEL
        return self.installed_

    async def render_generate(self, **kw: Any) -> tuple[bytes, Any, Any]:
        self.asked.append(kw)
        if self.gate is not None:
            await self.gate.wait()
        if self.error is not None:
            raise self.error
        return png(), None, None


@dataclass
class FakeStore:
    rows: dict[int, dict[str, Any]] = field(default_factory=dict)
    on: bool = True
    gone: bool = False

    async def game_pictures_on(self, ctx: SessionContext, game: int) -> bool:
        return self.on

    async def add_picture(
        self, ctx: SessionContext, game: int, *, at: int, source: str, prompt: str
    ) -> int | None:
        if self.gone:
            return None
        n = len(self.rows) + 1
        self.rows[n] = {"game": game, "at": at, "source": source, "prompt": prompt}
        self.rows[n]["status"] = "painting"
        return n

    async def finish_picture(
        self, ctx: SessionContext, number: int, *, image_key: str | None, reason: str | None = None
    ) -> bool:
        row = self.rows.get(number)
        if row is None:
            return False
        row.update(status="ready" if image_key else "failed", key=image_key, reason=reason)
        return True


@dataclass
class FakeBlobs:
    kept: dict[str, bytes] = field(default_factory=dict)
    deleted: list[str] = field(default_factory=list)

    async def put(self, data: bytes) -> str:
        key = f"{len(self.kept):064x}"
        self.kept[key] = data
        return key

    async def delete(self, sha256: str) -> bool:
        self.deleted.append(sha256)
        return self.kept.pop(sha256, None) is not None


def painter(render: FakeRender | None, store: FakeStore, blobs: FakeBlobs) -> ScenePainter:
    return ScenePainter(store, blobs, render=lambda: render)  # type: ignore[arg-type]


async def drain(p: ScenePainter) -> None:
    await asyncio.gather(*p._tasks.values(), return_exceptions=True)


def test_the_prompt_is_the_place_and_what_is_seen_cut_at_a_sentence_then_the_style() -> None:
    got = picture_prompt("  The airlock\n hisses open. ", place="Dock nine")
    assert got == f"Dock nine. The airlock hisses open. {STYLE}"
    long = " ".join(f"Sentence number {i} is here." for i in range(80))
    cut = picture_prompt(long)
    body = cut[: -len(STYLE) - 1]
    assert len(body) <= WORDS_MAX and body.endswith(".")
    # One run-on sentence past the cap is still cut, not dropped.
    assert len(picture_prompt("x" * 2000)) == WORDS_MAX + 1 + len(STYLE)
    assert picture_prompt("", place="Bay") == f"Bay {STYLE}"


async def test_a_picture_paints_in_the_background_and_lands_as_a_webp() -> None:
    render, store, blobs = FakeRender(gate=asyncio.Event()), FakeStore(), FakeBlobs()
    p = painter(render, store, blobs)
    assert p.available() and await p.wanted(CTX, 3)
    number = await p.paint(CTX, 3, at=4, source="scene", words="Dust.", place="Dock")
    assert store.rows[number]["status"] == "painting" and p.painting(3)
    # One at a time per game: a second ask while it paints is refused, not queued.
    with pytest.raises(PictureBusyError):
        await p.paint(CTX, 3, at=5, source="asked", words="More dust.")
    assert await p.try_paint(CTX, 3, at=5, source="moment", words="x") is None
    render.gate.set()  # type: ignore[union-attr]
    await drain(p)
    row = store.rows[number]
    assert row["status"] == "ready" and row["at"] == 4 and row["prompt"].startswith("Dock. Dust.")
    assert render.asked[0]["aspect"] == "wide" and render.asked[0]["resolution"] == "small"
    assert blobs.kept[row["key"]][:4] == b"RIFF" and not p.painting(3)


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (NoRoomError("Not enough free memory: 3.0 GB free."), "Not enough free memory: 3.0 GB"),
        (ImageGenInterrupted("stop"), "The render was stopped."),
        (ImageGenError("dead"), "The image model did not respond."),
        (RuntimeError("boom"), "The picture could not be painted."),
        (ModelNotInstalledError("Download it."), "Download it."),
    ],
)
async def test_a_failed_render_says_why_on_the_picture(error: BaseException, reason: str) -> None:
    store, blobs = FakeStore(), FakeBlobs()
    p = painter(FakeRender(error=error), store, blobs)
    number = await p.try_paint(CTX, 1, at=0, source="scene", words="Dust.")
    assert number is not None
    await drain(p)
    assert store.rows[number]["status"] == "failed"
    assert store.rows[number]["reason"].startswith(reason) and blobs.kept == {}


async def test_no_model_or_no_render_core_refuses_and_the_gm_skips() -> None:
    store, blobs = FakeStore(), FakeBlobs()
    none = painter(None, store, blobs)
    assert not none.available() and not await none.wanted(CTX, 1)
    with pytest.raises(PicturesUnavailableError, match="not set up"):
        await none.paint(CTX, 1, at=0, source="asked", words="x")
    missing = painter(FakeRender(installed_=False), store, blobs)
    with pytest.raises(PicturesUnavailableError, match="Settings"):
        await missing.paint(CTX, 1, at=0, source="asked", words="x")
    assert await missing.try_paint(CTX, 1, at=0, source="scene", words="x") is None
    assert store.rows == {}
    store.on = False
    assert not await painter(FakeRender(), store, blobs).wanted(CTX, 1)


async def test_a_game_gone_before_or_during_the_render_keeps_no_blob() -> None:
    store, blobs = FakeStore(gone=True), FakeBlobs()
    p = painter(FakeRender(), store, blobs)
    with pytest.raises(LookupError):
        await p.paint(CTX, 1, at=0, source="asked", words="x")
    store.gone = False
    render = FakeRender(gate=asyncio.Event())
    p = painter(render, store, blobs)
    number = await p.paint(CTX, 1, at=0, source="asked", words="x")
    del store.rows[number]  # the game was deleted, its rows cascading away
    render.gate.set()  # type: ignore[union-attr]
    await drain(p)
    assert blobs.kept == {} and len(blobs.deleted) == 1


async def test_cancel_marks_the_picture_failed_and_forget_drops_blobs() -> None:
    store, blobs = FakeStore(), FakeBlobs()
    render = FakeRender(gate=asyncio.Event())
    p = painter(render, store, blobs)
    number = await p.paint(CTX, 2, at=0, source="scene", words="x")
    await asyncio.sleep(0)
    await p.shutdown()
    assert store.rows[number]["status"] == "failed" and "restarted" in store.rows[number]["reason"]
    await p.cancel(2)  # nothing left to cancel
    blobs.kept["k" * 64] = b"x"
    await p.forget(["k" * 64])
    assert blobs.kept == {}


async def test_an_unsaveable_finish_and_an_undeletable_blob_are_only_logged() -> None:
    store, blobs = FakeStore(), FakeBlobs()

    async def broken(*_: Any, **__: Any) -> bool:
        raise RuntimeError("db down")

    store.finish_picture = broken  # type: ignore[method-assign]
    p = painter(FakeRender(), store, blobs)
    await p.paint(CTX, 1, at=0, source="scene", words="x")
    await drain(p)
    # Not saved: the blob nobody can show is let go.
    assert blobs.kept == {} and len(blobs.deleted) == 1

    async def stuck(sha256: str) -> bool:
        raise OSError("read-only")

    blobs.delete = stuck  # type: ignore[method-assign]
    await p.forget(["a" * 64])


def test_the_namespace_is_the_pictures_own() -> None:
    assert pictures.NAMESPACE == "rpg-pictures"


async def test_a_store_fault_starting_a_picture_never_reaches_the_game() -> None:
    store, blobs = FakeStore(), FakeBlobs()

    async def broken(*_: Any, **__: Any) -> int:
        raise RuntimeError("db down")

    store.add_picture = broken  # type: ignore[method-assign]
    p = painter(FakeRender(), store, blobs)
    assert await p.try_paint(CTX, 1, at=0, source="scene", words="x") is None


async def test_two_asks_at_once_start_one_picture() -> None:
    store, blobs = FakeStore(), FakeBlobs()
    started = asyncio.Event()
    release = asyncio.Event()
    add = store.add_picture

    async def slow(*a: Any, **kw: Any) -> int | None:
        started.set()
        await release.wait()
        return await add(*a, **kw)

    store.add_picture = slow  # type: ignore[method-assign]
    p = painter(FakeRender(), store, blobs)
    first = asyncio.create_task(p.paint(CTX, 1, at=0, source="scene", words="x"))
    await started.wait()
    # Mid-insert, the game already counts as painting.
    assert p.painting(1)
    with pytest.raises(PictureBusyError):
        await p.paint(CTX, 1, at=0, source="asked", words="y")
    release.set()
    await first
    await drain(p)
    assert len(store.rows) == 1
