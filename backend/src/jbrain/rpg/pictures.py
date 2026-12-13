"""Scene pictures: the box paints what the crew sees while the GM plays (owner, 2026-12-13).

Three things ask for one: a new scene the GM frames (a new place), a moment the GM marks with
its `show_picture` tool, and the owner's "Picture this" on the play screen. Each goes through
the shared render core (`image_gen/render.py`), so a picture renders beside the language model
or not at all, and never evicts it. A game's own switch (`rpg_games.pictures`) turns them off.

A render takes seconds warm and a minute or more cold, so it never holds a turn: the request
records a `painting` row anchored to the transcript line it shows under, and a task paints it
and marks it `ready` or `failed` with the reason. The picture lives beside the game, never in
its transcript, so the GM's context and the table's rules never see it. One picture paints per
game at a time: a second ask while one paints is refused rather than queued behind it, since a
scene the table has already left is not worth a minute of the box.

No LLM call here (rule 1); bytes go through the `BlobStore` (rule 2) and rows through the
RLS-scoped store (rule 3).
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import re
from collections.abc import Callable
from typing import Any, Final

import structlog
from PIL import Image

from jbrain.db.session import SessionContext
from jbrain.image_gen.comfyui import ImageGenError, ImageGenInterrupted
from jbrain.image_gen.render import (
    GEN_MODEL,
    ModelNotInstalledError,
    NoRoomError,
    RenderValidationError,
)
from jbrain.rpg.store import SqlRpg
from jbrain.storage import BlobStore

log = structlog.get_logger()

NAMESPACE: Final = "rpg-pictures"
# Wide at the 768 preset (768x448): a phone's chat column at 2x, a few seconds warm.
ASPECT: Final = "wide"
RESOLUTION: Final = "small"
# The scene's own words are kept to this: klein reads a paragraph, not a page, and a long
# narration's later sentences are dialogue and stakes, not what is in view.
WORDS_MAX: Final = 600
# One house look, so a game's pictures sit together. Literal, like the GM is told to be, and
# never lettering: klein draws text badly.
STYLE: Final = (
    "Cinematic wide shot, hard science fiction concept art: real engineering, worn and"
    " patched, realistic light and materials. No text, no lettering, no captions, no border."
)
_QUALITY: Final = 82
_SENTENCE = re.compile(r"(?<=[.!?])\s+")


class PictureBusyError(Exception):
    """A picture for this game is still painting."""


class PicturesUnavailableError(Exception):
    """The box can't paint: no image model wired or downloaded. The message says which."""


def picture_prompt(words: str, *, place: str = "") -> str:
    """What the image model is asked for: the place and what the crew sees, cut at a sentence
    inside `WORDS_MAX`, then the house style."""
    text = " ".join(str(words).split())
    if len(text) > WORDS_MAX:
        kept = ""
        for sentence in _SENTENCE.split(text):
            if len(kept) + len(sentence) + 1 > WORDS_MAX:
                break
            kept = f"{kept} {sentence}".strip()
        text = kept or text[:WORDS_MAX]
    place = " ".join(str(place).split())[:200]
    head = f"{place}. {text}" if place and text else place or text
    return f"{head} {STYLE}".strip()


def _webp(png: bytes) -> bytes:
    with Image.open(io.BytesIO(png)) as img:
        out = io.BytesIO()
        img.convert("RGB").save(out, format="WEBP", quality=_QUALITY, method=4)
        return out.getvalue()


def _reason(exc: BaseException) -> str:
    """Why a picture failed, in words for the play screen. The render core's own messages
    carry the numbers (free memory, the floor) that keep the owner out of a shell."""
    if isinstance(exc, NoRoomError | ModelNotInstalledError | RenderValidationError):
        return str(exc)
    if isinstance(exc, ImageGenInterrupted):
        return "The render was stopped."
    if isinstance(exc, ImageGenError):
        return "The image model did not respond."
    return "The picture could not be painted."


class ScenePainter:
    """Paints a game's pictures on the shared render core, one at a time per game.

    `render` is read when needed (it is wired on the ComfyUI gate, and may be absent)."""

    def __init__(
        self,
        store: SqlRpg,
        blobs: BlobStore,
        render: Callable[[], Any] = lambda: None,
    ) -> None:
        self._store = store
        self._blobs = blobs
        self._render = render
        self._tasks: dict[int, asyncio.Task[None]] = {}
        # Games whose picture is past the busy check but not yet a task: held from the check to
        # the task's start, so a GM trigger and the owner's ask can't both get through.
        self._starting: set[int] = set()
        # Why a picture cut off now failed, for the row: a game closed, or the box stopping.
        self._stop_reason = "The game was closed while its picture was painted."

    @property
    def blobs(self) -> BlobStore:
        return self._blobs

    def available(self) -> bool:
        """Whether this box can paint at all: the render core is wired and the model is here."""
        render = self._render()
        return render is not None and bool(render.installed(GEN_MODEL))

    def painting(self, game: int) -> bool:
        task = self._tasks.get(game)
        return game in self._starting or (task is not None and not task.done())

    async def wanted(self, ctx: SessionContext, game: int) -> bool:
        """Whether the GM should be offered pictures this turn: the box can paint and the
        game's switch is on."""
        return self.available() and await self._store.game_pictures_on(ctx, game)

    async def paint(
        self, ctx: SessionContext, game: int, *, at: int, source: str, words: str, place: str = ""
    ) -> int:
        """Start a picture under transcript line `at` and return its id at once; the render
        runs in the background. Refuses when the box can't paint or one is still painting."""
        if self._render() is None:
            raise PicturesUnavailableError("Image generation is not set up on this box.")
        if not self.available():
            raise PicturesUnavailableError(
                "The image model (FLUX.2 klein 4B) isn't downloaded on this box yet. Settings →"
                " Images downloads it."
            )
        if self.painting(game):
            raise PictureBusyError("A picture is still being painted; wait for it to land.")
        self._starting.add(game)
        try:
            prompt = picture_prompt(words, place=place)
            number = await self._store.add_picture(ctx, game, at=at, source=source, prompt=prompt)
            if number is None:
                raise LookupError("There is no such game.")
            self._tasks[game] = asyncio.create_task(self._work(ctx, game, number, prompt))
        finally:
            self._starting.discard(game)
        return number

    async def try_paint(
        self, ctx: SessionContext, game: int, *, at: int, source: str, words: str, place: str = ""
    ) -> int | None:
        """`paint` for the GM's own triggers: a box that can't paint, or a picture still
        painting, is no fault of the game's, so it is skipped and logged rather than raised."""
        try:
            return await self.paint(ctx, game, at=at, source=source, words=words, place=place)
        except (PictureBusyError, PicturesUnavailableError, LookupError) as exc:
            log.info("rpg.picture_skipped", game=game, source=source, why=str(exc))
            return None
        except Exception:  # noqa: BLE001 — a picture must never stop the game
            log.warning("rpg.picture_failed_to_start", game=game, exc_info=True)
            return None

    async def _work(self, ctx: SessionContext, game: int, number: int, prompt: str) -> None:
        key: str | None = None
        reason: str | None = None
        try:
            render = self._render()
            if render is None:
                raise PicturesUnavailableError("Image generation is not set up on this box.")
            png, _spec, _stats = await render.render_generate(
                prompt=prompt, aspect=ASPECT, resolution=RESOLUTION
            )
            key = await self._blobs.put(await asyncio.to_thread(_webp, png))
        except asyncio.CancelledError:
            reason = self._stop_reason
            raise
        except Exception as exc:  # noqa: BLE001 — every failure is reported on the picture
            reason = _reason(exc)
            log.warning("rpg.picture_failed", game=game, picture=number, why=reason)
        finally:
            await self._settle(ctx, number, key, reason)

    async def _settle(
        self, ctx: SessionContext, number: int, key: str | None, reason: str | None
    ) -> None:
        try:
            kept = await self._store.finish_picture(ctx, number, image_key=key, reason=reason)
        except Exception:  # noqa: BLE001 — the boot sweep marks it failed instead
            log.warning("rpg.picture_unsaved", picture=number, exc_info=True)
            kept = False
        if key is not None and not kept:
            # The game was deleted while it painted: nobody will ever show this blob.
            with contextlib.suppress(Exception):
                await self._blobs.delete(key)

    async def cancel(self, game: int) -> None:
        task = self._tasks.pop(game, None)
        if task is None or task.done():
            return
        task.cancel()
        with contextlib.suppress(Exception, asyncio.CancelledError):
            await asyncio.gather(task, return_exceptions=True)

    async def forget(self, keys: list[str]) -> None:
        """Delete the blobs of a deleted game's pictures. Content-addressed, but in a namespace
        only pictures use, and two renders never make the same bytes, so nothing else holds
        them."""
        for key in keys:
            try:
                await self._blobs.delete(key)
            except Exception:  # noqa: BLE001 — a stray file must not fail the delete
                log.warning("rpg.picture_blob_kept", key=key[:12], exc_info=True)

    async def shutdown(self) -> None:
        self._stop_reason = "The box restarted while this picture was painted."
        for game in list(self._tasks):
            await self.cancel(game)
