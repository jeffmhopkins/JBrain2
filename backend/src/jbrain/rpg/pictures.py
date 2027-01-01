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

A picture with a crew member in it, or a later picture of a place already painted, is an
edit instead: klein's edit model reads the earlier picture of the place (or a blank canvas for a
new one) and the crew's portraits, so faces and rooms stay the same from picture to picture
(owner, 2026-12-15). Tried on the box first: a face held from its portrait alone, a room was
re-drawn from a new angle, and two portraits side by side in one image held both faces.

No LLM call here (rule 1); bytes go through the `BlobStore` (rule 2) and rows through the
RLS-scoped store (rule 3).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import json
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, cast

import structlog
from PIL import Image

from jbrain import model_calls
from jbrain.db.session import SessionContext
from jbrain.image_gen.comfyui import ImageGenError, ImageGenInterrupted
from jbrain.image_gen.render import (
    GEN_HD_MODEL,
    ModelNotInstalledError,
    NoRoomError,
    RenderValidationError,
)
from jbrain.rpg.setting import ART_LOOK_MAX, ArtPiece, Setting
from jbrain.rpg.store import ArtRow, SqlRpg
from jbrain.storage import BlobStore

log = structlog.get_logger()

NAMESPACE: Final = "rpg-pictures"
ART_NAMESPACE: Final = "rpg-art"
# How many times a game's turns paint a failing piece again before only a forced load does.
ART_TRIES: Final = 3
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
# An edit's size: the edit keeps image 1's wide shape at this budget, 688x400, which on the box
# painted in 9 s against the plain picture's 11 s at 768x448 (2026-12-15).
EDIT_RESOLUTION: Final = "tiny"
# The blank canvas a new place is painted over: the plain picture's own shape.
CANVAS: Final = (768, 448)
# One portrait's side in a reference: the edit graph scales every image to its budget anyway.
FACE_SIDE: Final = 384
_SENTENCE = re.compile(r"(?<=[.!?])\s+")
# Spoken lines, in straight or curly quotes: a painter draws what is seen, not what is said.
_QUOTED = re.compile(r"\"[^\"]*\"|\u201c[^\u201d]*\u201d")
# The runner's own notices ("(The session ends here, at its budget.)"), never a scene.
# Capitalized words a roster name may hold that are not a name ("The voice behind door 24").
_NOT_NAMES: Final = frozenset(
    {"The", "Captain", "Doctor", "Commander", "Chief", "Mister", "Station", "Agent", "Unmet"}
)
_NOTICE = re.compile(r"^\s*\([^()]*\)\s*$")
# A blob key as the stores make it: anything else never reaches a blob store's path.
_DIGEST = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class _Refs:
    """What an edit is painted against: the place's earlier picture (a blob key in the
    pictures' own store), or none for a new place, and the portraits of the crew in view, in
    the groups each reference image holds them."""

    room: str | None
    faces: tuple[tuple[tuple[str, str], ...], ...]
    # The room is a pack place's picture (the `rpg-art` store), not one of the game's own.
    room_art: bool = False
    # A pack mood picture, last: its colors and light, never what is in it.
    mood: str | None = None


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


def picture_prompt(
    words: str,
    *,
    place: str = "",
    people: Mapping[str, str] | None = None,
    look: str = "",
) -> str:
    """What the image model is asked for: the house style and the pack's own look beside it
    (both lead, so a long scene doesn't drift off them), where they are, what is seen (cut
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
    look = _cut(" ".join(str(look).split()), ART_LOOK_MAX)
    parts = [STYLE, look, head, f"How they look. {' '.join(who)}" if who else "", NO_TEXT]
    return " ".join(p for p in parts if p)


def reference_prompt(
    prompt: str, *, room: bool, faces: Sequence[Sequence[str]], mood: bool = False
) -> str:
    """`prompt` told what its images are: image 1 the place to show again from a fitting angle
    (or a blank canvas to paint over), then each crew member's portrait, two to an image when
    three are in view (the edit model takes three images in all)."""
    lead = (
        "Image 1 shows the place: paint a new picture of the same place from a fitting angle,"
        " keeping its look, colors and details."
        if room
        else "Replace image 1 entirely with a new picture."
    )
    who = []
    for number, group in enumerate(faces, start=2):
        if len(group) == 1:
            who.append(f"{group[0]} is the person in image {number}.")
        else:
            who.append(f"{group[0]} is on the left in image {number}, {group[1]} on the right.")
    keep = " Keep each face as it is in their image." if who else ""
    feel = (
        f"Match the colors, light and mood of image {2 + len(faces)}, not what is in it."
        if mood
        else ""
    )
    return " ".join(p for p in [f"{lead}{keep}", *who, feel, prompt] if p)


def art_pieces(setting: Setting) -> list[tuple[str, str, str]]:
    """What a pack's art block asks the box to paint, as (kind, piece, prompt): each mood
    picture and place from its own words, in the house style and the pack's look."""
    art = setting.art
    return [
        *(("mood", m.id, picture_prompt(m.words, look=art.look)) for m in art.mood),
        *(("place", p.id, picture_prompt(p.words, look=art.look)) for p in art.places),
    ]


def place_token(pack: str, piece: str, prompt: str) -> str:
    """What the game's state keeps of the pack place a scene is set at: never its id, which is
    the book's own words, since the state reaches the play screen and guests (plan §1). Keyed
    on the place's whole prompt, so a short id ("hub") can't be guessed back from it."""
    return hashlib.sha256(f"rpg-place\0{pack}\0{piece}\0{prompt}".encode()).hexdigest()[:16]


def scene_place(setting: Setting, piece: str) -> str:
    """`place_token` of one of the pack's places, from its parsed words."""
    prompts = {(k, p): prompt for k, p, prompt in art_pieces(setting)}
    return place_token(setting.id, piece, prompts[("place", piece)])


def art_places(setting: Setting, chapter: str) -> list[ArtPiece]:
    """The pack places the GM may set a scene at in this chapter: its own, and any with none."""
    return [p for p in setting.art.places if not p.chapter or p.chapter == chapter]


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


async def face_book(store: SqlRpg, ctx: SessionContext, state: Mapping[str, Any]) -> dict[str, str]:
    """Each crew member's portrait, by name: the key of the picture their character sheet
    keeps. NPCs have none; they are painted from their looks alone."""
    book: dict[str, str] = {}
    for seat in state.get("seats") or []:
        sheet = seat.get("sheet") or {}
        number = seat.get("character_id")
        if not sheet.get("name") or not isinstance(number, int):
            continue
        found = await store.character(ctx, number)
        key = found.portrait_key if found is not None else None
        if key and _DIGEST.fullmatch(key):
            book[str(sheet["name"])] = key
    return book


def scene_start(transcript: Sequence[Mapping[str, Any]], at: int) -> int | None:
    """Where the scene line `at` is in began: its framing's index, or None before any."""
    for index in range(min(at, len(transcript) - 1), -1, -1):
        if transcript[index].get("t") == "scene":
            return index
    return None


def _canvas() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", CANVAS, (40, 40, 44)).save(out, format="PNG")
    return out.getvalue()


def _png(data: bytes) -> bytes:
    """A reference re-read and written as a PNG, so a damaged file fails here, where the plain
    picture can still paint, and never inside the image model."""
    with Image.open(io.BytesIO(data)) as img:
        out = io.BytesIO()
        img.convert("RGB").save(out, format="PNG")
        return out.getvalue()


def _side_by_side(portraits: Sequence[bytes]) -> bytes:
    """Portraits as one PNG, each `FACE_SIDE` square, left to right."""
    sheet = Image.new("RGB", (FACE_SIDE * len(portraits), FACE_SIDE))
    for index, data in enumerate(portraits):
        with Image.open(io.BytesIO(data)) as img:
            face = img.convert("RGB").resize((FACE_SIDE, FACE_SIDE))
            sheet.paste(face, (FACE_SIDE * index, 0))
    out = io.BytesIO()
    sheet.save(out, format="PNG")
    return out.getvalue()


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
        portraits: BlobStore | None = None,
        art: BlobStore | None = None,
    ) -> None:
        self._store = store
        self._blobs = blobs
        self._render = render
        self._portraits = portraits
        # Pack art (RPG_PACK_ART_PLAN.md A2): painted once per pack, one piece at a time.
        self._art = art
        self._art_task: asyncio.Task[None] | None = None
        self._art_waiting: dict[str, SessionContext] = {}
        # Each pack's art as last synced in this process, so a game's turn doesn't re-sync it.
        self._art_synced: dict[str, str] = {}
        self._art_stopped = False
        # Each piece's failures in this process, by its prompt: retried by a game's turn only
        # `ART_TRIES` times, so a piece that always fails can't take a render every turn.
        self._art_failures: dict[tuple[str, str, str, str], int] = {}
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
        """Whether this box can paint at all: the render core is wired and a klein it may use is
        here (the 4B, or the HD when the owner switched the 4B off or removed it)."""
        render = self._render()
        return render is not None and render.resolved("generate") is not None

    # ---------- a pack's own art (RPG_PACK_ART_PLAN.md A2) ----------

    async def load_art(self, ctx: SessionContext, setting: Setting, *, force: bool = False) -> None:
        """Bring a pack's art rows to what its `art` block asks for, and paint what waits, in
        the background, one piece at a time. Once per pack's art in this process unless
        `force`d: a game's every turn calls this, and only the first does anything."""
        pieces = art_pieces(setting)
        digest = hashlib.sha256(json.dumps(pieces).encode()).hexdigest()
        if not force and self._art_synced.get(setting.id) == digest:
            return
        if force:
            self._art_failures = {k: n for k, n in self._art_failures.items() if k[0] != setting.id}
        # Without a model there is nothing to paint: not synced, so the first load once it is
        # here does it, and no turn before then pays for a sync.
        if self._art is None or self._art_stopped or (pieces and not self.available()):
            return
        stale = await self._store.sync_pack_art(ctx, setting.id, pieces)
        for key in stale:
            with contextlib.suppress(Exception):
                await self._art.delete(key)
        self._art_synced[setting.id] = digest
        if pieces and not self._art_stopped:
            self._art_waiting[setting.id] = ctx
            if self._art_task is None or self._art_task.done():
                self._art_task = asyncio.create_task(self._paint_art())

    async def art_progress(self, ctx: SessionContext, pack: str) -> list[ArtRow]:
        return await self._store.pack_art(ctx, pack)

    async def _paint_art(self) -> None:
        while self._art_waiting:
            pack = next(iter(self._art_waiting))
            ctx = self._art_waiting.pop(pack)
            done: set[tuple[str, str]] = set()
            while True:
                try:
                    # Read again before each piece: a pack reloaded meanwhile paints its new
                    # words, not the old ones the finish would then throw away.
                    row = next(
                        (
                            r
                            for r in await self._store.pack_art(ctx, pack)
                            if r.status == "waiting" and (r.kind, r.piece) not in done
                        ),
                        None,
                    )
                except Exception:  # noqa: BLE001 — the next load tries the pack again
                    log.warning("rpg.pack_art_unread", pack=pack, exc_info=True)
                    self._art_synced.pop(pack, None)
                    break
                if row is None:
                    break
                if not self.available():
                    # Left waiting, and the next load paints it once the model is here.
                    self._art_synced.pop(pack, None)
                    break
                done.add((row.kind, row.piece))
                if not await self._paint_piece(ctx, row):
                    tried = (row.pack, row.kind, row.piece, row.prompt)
                    self._art_failures[tried] = self._art_failures.get(tried, 0) + 1
                    if self._art_failures[tried] < ART_TRIES:
                        # Synced again by the next load (a game's turn), which sets it waiting.
                        self._art_synced.pop(pack, None)

    async def _paint_piece(self, ctx: SessionContext, row: ArtRow) -> bool:
        """Paint one piece; whether it was painted."""
        art, render = self._art, self._render()
        assert art is not None and render is not None
        key: str | None = None
        reason: str | None = None
        try:
            # Painted once and never in play, so the slower HD klein's better reading of the
            # words is worth its time where the box has it (owner, 2026-12-15).
            # Switched off counts as absent, so the fallback below isn't the same render twice.
            hd = render.resolved("generate", GEN_HD_MODEL) == GEN_HD_MODEL
            with model_calls.about(purpose="Painting a campaign's art pack"):
                try:
                    png, _spec, _stats = await render.render_generate(
                        prompt=row.prompt,
                        aspect=ASPECT,
                        resolution=RESOLUTION,
                        model=GEN_HD_MODEL if hd else None,
                    )
                except NoRoomError:
                    if not hd:
                        raise
                    # The 9B wants room the warm language model may hold; the 4B fits beside
                    # it. Blank, so a removed or switched-off 4B refuses plainly rather than as
                    # missing.
                    png, _spec, _stats = await render.render_generate(
                        prompt=row.prompt, aspect=ASPECT, resolution=RESOLUTION
                    )
            key = await art.put(await asyncio.to_thread(_webp, png))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — every failure is kept on the piece
            reason = _reason(exc)
            # A place by its token: its id is the book's own words.
            piece = (
                place_token(row.pack, row.piece, row.prompt) if row.kind == "place" else row.piece
            )
            log.warning("rpg.pack_art_failed", pack=row.pack, piece=piece, why=reason)
        try:
            kept = await self._store.finish_art(
                ctx,
                row.pack,
                row.kind,
                row.piece,
                prompt=row.prompt,
                image_key=key,
                reason=reason,
            )
        except Exception:  # noqa: BLE001 — left waiting; the next load paints it again
            log.warning("rpg.pack_art_unsaved", pack=row.pack, exc_info=True)
            kept = False
        if key is not None and not kept:
            with contextlib.suppress(Exception):
                await art.delete(key)
        return key is not None and kept

    async def drop_art(self, ctx: SessionContext, pack: str) -> None:
        """Let go of a removed pack's art: its rows and pictures."""
        self._art_waiting.pop(pack, None)
        self._art_synced.pop(pack, None)
        for key in await self._store.sync_pack_art(ctx, pack, []):
            if self._art is not None:
                with contextlib.suppress(Exception):
                    await self._art.delete(key)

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
        faces: Mapping[str, str] | None = None,
        scene_from: int | None = None,
        hidden: Collection[int] = (),
        look: str = "",
        pack: str = "",
        art_place: str = "",
    ) -> int:
        """Start a picture under transcript line `at` and return its id at once; the render
        runs in the background. Refuses when the box can't paint or one is still painting.
        `faces` (name to portrait key) and `scene_from` (where the scene began, None for a new
        place) let it paint against the crew's portraits and the place's earlier picture;
        `hidden` are lines taken back, whose pictures are not the story any more; `look` is
        the game's pack's own style line, and `pack` and `art_place` its pack's art: a mood
        picture's light, and the picture of the pack place the scene is set at."""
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
            plain = picture_prompt(words, place=place, people=people, look=look)
            # Matched against the words the prompt keeps, so a face is never sent for someone
            # only the cut-off end of a narration names.
            kept_place = _cut(" ".join(str(place).split()), PLACE_MAX)
            seen = f"{kept_place} {_cut(' '.join(str(words).split()), WORDS_MAX)}"
            refs = await self._refs(
                ctx, game, at, seen, faces, scene_from, hidden, pack=pack, art_place=art_place
            )
            prompt = (
                plain
                if refs is None
                else reference_prompt(
                    plain,
                    room=refs.room is not None,
                    faces=[[name for name, _ in group] for group in refs.faces],
                    mood=refs.mood is not None,
                )
            )
            number = await self._store.add_picture(ctx, game, at=at, source=source, prompt=prompt)
            if number is None:
                raise LookupError("There is no such game.")
            self._tasks[game] = asyncio.create_task(
                self._work(ctx, game, number, prompt, plain, refs)
            )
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
        faces: Mapping[str, str] | None = None,
        scene_from: int | None = None,
        hidden: Collection[int] = (),
        look: str = "",
        pack: str = "",
        art_place: str = "",
    ) -> int | None:
        """`paint` for the GM's own triggers: a box that can't paint, or a picture still
        painting, is no fault of the game's, so it is skipped and logged rather than raised."""
        try:
            return await self.paint(
                ctx,
                game,
                at=at,
                source=source,
                words=words,
                place=place,
                people=people,
                faces=faces,
                scene_from=scene_from,
                hidden=hidden,
                look=look,
                pack=pack,
                art_place=art_place,
            )
        except (PictureBusyError, PicturesUnavailableError, LookupError) as exc:
            log.info("rpg.picture_skipped", game=game, source=source, why=str(exc))
            return None
        except Exception:  # noqa: BLE001 — a picture must never stop the game
            log.warning("rpg.picture_failed_to_start", game=game, exc_info=True)
            return None

    async def _refs(
        self,
        ctx: SessionContext,
        game: int,
        at: int,
        seen: str,
        faces: Mapping[str, str] | None,
        scene_from: int | None,
        hidden: Collection[int],
        *,
        pack: str = "",
        art_place: str = "",
    ) -> _Refs | None:
        """What this picture is painted against, or None to paint it plain: the edit model is
        not here, or nobody with a portrait is in view, the place has no picture yet and the
        pack has no art to lend it."""
        render = self._render()
        if render is None or render.resolved("edit") is None:
            return None
        named = [
            (name, key)
            for name, key in (faces or {}).items()
            if self._portraits is not None and _named(name, seen)
        ][:PEOPLE_MAX]
        room: str | None = None
        if scene_from is not None:
            try:
                painted = await self._store.scene_pictures(ctx, game, start=scene_from, at=at)
            except Exception:  # noqa: BLE001 — a picture paints without its room, not at all
                log.warning("rpg.picture_room_unread", game=game, exc_info=True)
                painted = []
            # The scene's first picture, not its newest: each edit of the one before would
            # carry its drift and flaws on through a long scene.
            here = [
                p.image_key
                for p in painted
                if p.image_key and _DIGEST.fullmatch(p.image_key) and p.at not in hidden
            ]
            room = here[0] if here else None
        art = await self._ready_art(ctx, pack) if pack else []
        # A scene at a pack place with nothing painted of it yet starts from the place's own
        # picture; once the scene has one, that is the room, as for any other place.
        place_key = next(
            (
                r.image_key
                for r in art
                if r.kind == "place"
                and art_place
                and place_token(pack, r.piece, r.prompt) == art_place
            ),
            None,
        )
        room_art = room is None and place_key is not None
        if room_art:
            room = place_key
        # Three images in all: the place, then one face an image, two side by side for three.
        groups = [named] if len(named) < 3 else [named[:2], named[2:]]
        if len(named) == 2:
            groups = [named[:1], named[1:]]
        groups = [g for g in groups if g]
        # The first by id, so repainting a mood never swaps which one the scenes follow.
        moods = [r.image_key for r in sorted(art, key=lambda r: r.piece) if r.kind == "mood"]
        mood = moods[0] if moods and len(groups) < 2 else None
        if not named and room is None and mood is None:
            return None
        return _Refs(room, tuple(tuple(g) for g in groups), room_art=room_art, mood=mood)

    async def _ready_art(self, ctx: SessionContext, pack: str) -> list[ArtRow]:
        """A pack's painted art, or none when it can't be read."""
        if self._art is None:
            return []
        try:
            rows = await self._store.pack_art(ctx, pack)
        except Exception:  # noqa: BLE001 — a picture paints without its pack's art
            log.warning("rpg.pack_art_unread", pack=pack, exc_info=True)
            return []
        return [
            r
            for r in rows
            if r.status == "ready" and r.image_key and _DIGEST.fullmatch(r.image_key)
        ]

    async def _edit_images(self, refs: _Refs) -> list[bytes]:
        """The edit's images, read and laid out; raises when a picture or portrait is gone."""
        portraits = self._portraits
        assert portraits is not None or not refs.faces
        art = self._art
        if refs.room:
            where = art if refs.room_art and art is not None else self._blobs
            room = await asyncio.to_thread(_png, await where.get(refs.room))
        else:
            room = await asyncio.to_thread(_canvas)
        images = [room]
        for group in refs.faces:
            read = [await portraits.get(key) for _, key in group]  # type: ignore[union-attr]
            if len(read) == 1:
                images.append(await asyncio.to_thread(_png, read[0]))
            else:
                images.append(await asyncio.to_thread(_side_by_side, read))
        if refs.mood and art is not None:
            images.append(await asyncio.to_thread(_png, await art.get(refs.mood)))
        return images

    async def _paint(
        self, render: Any, game: int, prompt: str, plain: str, refs: _Refs | None
    ) -> tuple[bytes, bool]:
        """The picture, and whether it is the plain one painted instead of the edit asked."""
        if refs is not None:
            try:
                images = await self._edit_images(refs)
                png, _spec = await render.render_edit(
                    prompt=prompt,
                    source_bytes=images[0],
                    extra_sources=images[1:],
                    resolution=EDIT_RESOLUTION,
                )
                return cast(bytes, png), False
            except ModelNotInstalledError:
                log.info("rpg.picture_edit_model_gone", game=game)
            except (ImageGenError, NoRoomError, RenderValidationError, asyncio.CancelledError):
                raise
            except Exception:  # noqa: BLE001 — a reference gone or damaged since the ask
                log.info("rpg.picture_refs_gone", game=game, exc_info=True)
        png, _spec, _stats = await render.render_generate(
            prompt=plain, aspect=ASPECT, resolution=RESOLUTION
        )
        return cast(bytes, png), refs is not None

    async def _work(
        self,
        ctx: SessionContext,
        game: int,
        number: int,
        prompt: str,
        plain: str,
        refs: _Refs | None = None,
    ) -> None:
        key: str | None = None
        reason: str | None = None
        # The row keeps the prompt actually painted, which a reference gone since changes.
        painted: str | None = None
        try:
            render = self._render()
            if render is None:
                raise PicturesUnavailableError("Image generation is not set up on this box.")
            with model_calls.about(purpose="Painting a campaign picture"):
                png, fell_back = await self._paint(render, game, prompt, plain, refs)
            painted = plain if fell_back else None
            key = await self._blobs.put(await asyncio.to_thread(_webp, png))
        except asyncio.CancelledError:
            reason = self._stop_reason
            raise
        except Exception as exc:  # noqa: BLE001 — every failure is reported on the picture
            reason = _reason(exc)
            log.warning("rpg.picture_failed", game=game, picture=number, why=reason)
        finally:
            await self._settle(ctx, number, key, reason, painted)

    async def _settle(
        self,
        ctx: SessionContext,
        number: int,
        key: str | None,
        reason: str | None,
        prompt: str | None = None,
    ) -> None:
        try:
            kept = await self._store.finish_picture(
                ctx, number, image_key=key, reason=reason, prompt=prompt
            )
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
        self._art_stopped = True
        if self._art_task is not None and not self._art_task.done():
            self._art_task.cancel()
            with contextlib.suppress(Exception, asyncio.CancelledError):
                await self._art_task
        for game in list(self._tasks):
            await self.cancel(game)
