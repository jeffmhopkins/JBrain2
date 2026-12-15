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
from collections.abc import Callable, Mapping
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
PLACE_MAX: Final = 300
# A person in view is painted from their look, cut to this, and at most this many of them.
LOOK_MAX: Final = 220
PEOPLE_MAX: Final = 3
# One house look, the crew portraits' own (owner, 2026-12-14: "I like the style it painted
# the characters in"), so a game's pictures sit beside its faces. It leads the prompt: put
# last, a long scene drifted back to photoreal on the box.
STYLE: Final = (
    "Painterly science-fiction illustration, soft rim light, muted colors, grounded hard"
    " science fiction with worn and patched real engineering."
)
# Never lettering: klein draws text badly.
NO_TEXT: Final = "No text, no lettering, no captions, no border."
_QUALITY: Final = 82
_SENTENCE = re.compile(r"(?<=[.!?])\s+")
# Spoken lines, in straight or curly quotes: a painter draws what is seen, not what is said.
_QUOTED = re.compile(r"\"[^\"]*\"|\u201c[^\u201d]*\u201d")
# The runner's own notices ("(The session ends here, at its budget.)"), never a scene.
# Capitalized words a roster name may hold that are not a name ("The voice behind door 24").
_NOT_NAMES: Final = frozenset(
    {"The", "Captain", "Doctor", "Commander", "Chief", "Mister", "Station", "Agent", "Unmet"}
)
_NOTICE = re.compile(r"^\s*\([^()]*\)\s*$")


class PictureBusyError(Exception):
    """A picture for this game is still painting."""


class PicturesUnavailableError(Exception):
    """The box can't paint: no image model wired or downloaded. The message says which."""


def visible(narration: str) -> str:
    """What a narration shows, for the painter: its spoken lines and its questions to the
    players dropped, and a notice of the runner's own reads as nothing. On the box "Picture
    this" painted the budget notice as flowers, and a line that was all dialogue as two
    strangers in a diner (2026-12-14)."""
    text = str(narration)
    if _NOTICE.match(text):
        return ""
    text = " ".join(_QUOTED.sub(" ", text).split())
    kept = [s for s in _SENTENCE.split(text) if s and not s.rstrip().endswith("?")]
    return " ".join(kept).strip()


def _cut(text: str, limit: int) -> str:
    """`text` cut at a sentence inside `limit`, or hard at it for one run-on sentence."""
    if len(text) <= limit:
        return text
    kept = ""
    for sentence in _SENTENCE.split(text):
        if len(kept) + len(sentence) + 1 > limit:
            break
        kept = f"{kept} {sentence}".strip()
    return kept or text[:limit]


def _named(name: str, text: str) -> bool:
    """Whether a person is named in `text`, by full name or by any one of their names alone:
    the GM calls a man "Hahsh" as often as "Dalglee Hahsh"."""
    names = {name.strip(), *re.findall(r"[A-Z][\w'-]{2,}", name)} - _NOT_NAMES
    return any(re.search(rf"(?<!\w){re.escape(n)}(?!\w)", text) for n in names if n)


def picture_prompt(words: str, *, place: str = "", people: Mapping[str, str] | None = None) -> str:
    """What the image model is asked for: the house style, where they are, what is seen (cut
    at a sentence inside `WORDS_MAX`), then how each person named in it looks. Never the
    scene's title: "The Silent Calendula" was painted as flowers (2026-12-14)."""
    text = _cut(" ".join(str(words).split()), WORDS_MAX)
    place = _cut(" ".join(str(place).split()), PLACE_MAX)
    head = f"{place} {text}".strip() if place and place not in text else text or place
    seen = f"{place} {text}"
    who = [
        f"{name}: {_cut(' '.join(str(look).split()), LOOK_MAX)}"
        for name, look in (people or {}).items()
        if str(look).strip() and _named(name, seen)
    ][:PEOPLE_MAX]
    parts = [STYLE, head, f"How they look. {' '.join(who)}" if who else "", NO_TEXT]
    return " ".join(p for p in parts if p)


async def look_book(
    store: SqlRpg, ctx: SessionContext, campaign: int, state: Mapping[str, Any]
) -> dict[str, str]:
    """How each person the crew may see looks, by name: each crew member's saved look, and
    each NPC's from the table's roster (their `look`, else what the crew knows of them). Only
    the table's rows: the painter shows what the crew sees."""
    book: dict[str, str] = {}
    for seat in state.get("seats") or []:
        sheet = seat.get("sheet") or {}
        number = seat.get("character_id")
        if not sheet.get("name") or not isinstance(number, int):
            continue
        found = await store.character(ctx, number)
        look = (found.story or {}).get("look") if found is not None else None
        if isinstance(look, str) and look.strip():
            book[str(sheet["name"])] = look
    for note in await store.notes(ctx, campaign, "npc"):
        if note.visibility != "table":
            continue
        name = str(note.body.get("name") or "").strip()
        look = note.body.get("look") or note.body.get("known")
        if name and isinstance(look, str) and look.strip() and name not in book:
            book[name] = look
    return book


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
        self,
        ctx: SessionContext,
        game: int,
        *,
        at: int,
        source: str,
        words: str,
        place: str = "",
        people: Mapping[str, str] | None = None,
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
            prompt = picture_prompt(words, place=place, people=people)
            number = await self._store.add_picture(ctx, game, at=at, source=source, prompt=prompt)
            if number is None:
                raise LookupError("There is no such game.")
            self._tasks[game] = asyncio.create_task(self._work(ctx, game, number, prompt))
        finally:
            self._starting.discard(game)
        return number

    async def try_paint(
        self,
        ctx: SessionContext,
        game: int,
        *,
        at: int,
        source: str,
        words: str,
        place: str = "",
        people: Mapping[str, str] | None = None,
    ) -> int | None:
        """`paint` for the GM's own triggers: a box that can't paint, or a picture still
        painting, is no fault of the game's, so it is skipped and logged rather than raised."""
        try:
            return await self.paint(
                ctx, game, at=at, source=source, words=words, place=place, people=people
            )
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
