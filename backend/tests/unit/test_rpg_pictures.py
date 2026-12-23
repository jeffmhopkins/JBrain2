"""Scene pictures (`rpg/pictures.py`): the prompt the image model is given, and the painter's
background render, its refusals, and the row it leaves (ready, or failed with why). The render
core, the store and the blob store are faked; no image model runs."""

from __future__ import annotations

import asyncio
import io
from dataclasses import dataclass, field, replace
from typing import Any

import pytest
from PIL import Image

from jbrain.db.session import SessionContext
from jbrain.image_gen.comfyui import ImageGenError, ImageGenInterrupted
from jbrain.image_gen.render import (
    EDIT_MODEL,
    GEN_HD_MODEL,
    GEN_MODEL,
    ModelNotInstalledError,
    NoRoomError,
)
from jbrain.rpg import pictures
from jbrain.rpg.pictures import (
    NO_TEXT,
    STYLE,
    WORDS_MAX,
    PictureBusyError,
    PicturesUnavailableError,
    ScenePainter,
    picture_prompt,
    reference_prompt,
)
from jbrain.rpg.setting import ART_LOOK_MAX, Art, ArtPiece, Setting, load_settings
from jbrain.rpg.store import ArtRow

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
    edit_installed: bool = False
    edits: list[dict[str, Any]] = field(default_factory=list)
    hd_installed: bool = False

    def installed(self, model_id: str) -> bool:
        assert model_id in (GEN_MODEL, EDIT_MODEL, GEN_HD_MODEL)
        if model_id == GEN_HD_MODEL:
            return self.hd_installed
        return self.installed_ if model_id == GEN_MODEL else self.edit_installed

    def resolved(self, kind: str, model: str | None = None) -> str | None:
        # As the core: a named model that is on but not here is refused, not swapped.
        if kind == "edit":
            return EDIT_MODEL if self.edit_installed and model in (None, EDIT_MODEL) else None
        if model is not None:
            return model if self.installed(model) else None
        return next((m for m in (GEN_MODEL, GEN_HD_MODEL) if self.installed(m)), None)

    async def render_edit(self, **kw: Any) -> tuple[bytes, Any]:
        self.edits.append(kw)
        if self.error is not None:
            raise self.error
        return png(), None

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
    painted: list[Any] = field(default_factory=list)
    art: dict[tuple[str, str, str], ArtRow] = field(default_factory=dict)
    art_broken: bool = False

    async def sync_pack_art(
        self, ctx: SessionContext, pack: str, pieces: list[tuple[str, str, str]]
    ) -> list[str]:
        wanted = {(pack, k, p): prompt for k, p, prompt in pieces}
        held = {k: r for k, r in self.art.items() if k[0] == pack}
        stale = [
            r.image_key
            for k, r in held.items()
            if r.image_key and (k not in wanted or wanted[k] != r.prompt)
        ]
        for k in held.keys() - wanted.keys():
            del self.art[k]
        for k, prompt in wanted.items():
            old = self.art.get(k)
            if old is None or old.prompt != prompt or old.status == "failed":
                self.art[k] = ArtRow(*k, prompt, "waiting", None, None)
        return stale

    async def pack_art(self, ctx: SessionContext, pack: str) -> list[ArtRow]:
        if self.art_broken:
            raise OSError("unreadable")
        return [r for k, r in sorted(self.art.items()) if k[0] == pack]

    async def finish_art(
        self,
        ctx: SessionContext,
        pack: str,
        kind: str,
        piece: str,
        *,
        prompt: str,
        image_key: str | None,
        reason: str | None = None,
    ) -> bool:
        row = self.art.get((pack, kind, piece))
        if row is None or row.prompt != prompt or row.status != "waiting":
            return False
        status = "ready" if image_key else "failed"
        self.art[(pack, kind, piece)] = replace(
            row, status=status, image_key=image_key, reason=reason
        )
        return True

    async def scene_pictures(
        self, ctx: SessionContext, game: int, *, start: int, at: int
    ) -> list[Any]:
        kept = [
            p
            for p in self.painted
            if p.status == "ready" and p.source != "asked" and start <= p.at <= at
        ]
        return sorted(kept, key=lambda p: p.at)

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
        self,
        ctx: SessionContext,
        number: int,
        *,
        image_key: str | None,
        reason: str | None = None,
        prompt: str | None = None,
    ) -> bool:
        row = self.rows.get(number)
        if row is None:
            return False
        row.update(status="ready" if image_key else "failed", key=image_key, reason=reason)
        if prompt is not None:
            row["prompt"] = prompt
        return True


@dataclass
class FakeBlobs:
    kept: dict[str, bytes] = field(default_factory=dict)
    deleted: list[str] = field(default_factory=list)

    async def put(self, data: bytes) -> str:
        key = f"{len(self.kept):064x}"
        self.kept[key] = data
        return key

    async def get(self, sha256: str) -> bytes:
        return self.kept[sha256]

    async def delete(self, sha256: str) -> bool:
        self.deleted.append(sha256)
        return self.kept.pop(sha256, None) is not None


def painter(
    render: FakeRender | None,
    store: FakeStore,
    blobs: FakeBlobs,
    portraits: FakeBlobs | None = None,
    art: FakeBlobs | None = None,
) -> ScenePainter:
    return ScenePainter(
        store,  # type: ignore[arg-type]
        blobs,  # type: ignore[arg-type]
        render=lambda: render,
        portraits=portraits,  # type: ignore[arg-type]
        art=art,  # type: ignore[arg-type]
    )


async def drain(p: ScenePainter) -> None:
    await asyncio.gather(*p._tasks.values(), return_exceptions=True)


def test_the_prompt_is_the_style_the_place_and_what_is_seen_cut_at_a_sentence() -> None:
    got = picture_prompt("  The airlock\n hisses open. ", place="Dock nine, in orbit.")
    assert got == f"{STYLE} Dock nine, in orbit. The airlock hisses open. {NO_TEXT}"
    long = " ".join(f"Sentence number {i} is here." for i in range(80))
    body = picture_prompt(long)[len(STYLE) + 1 : -len(NO_TEXT) - 1]
    assert len(body) <= WORDS_MAX and body.endswith(".")
    # One run-on sentence past the cap is still cut, not dropped.
    assert len(picture_prompt("x" * 2000)) == len(STYLE) + 1 + WORDS_MAX + 1 + len(NO_TEXT)
    assert picture_prompt("", place="Bay") == f"{STYLE} Bay {NO_TEXT}"
    # A place the words already hold is not said twice.
    assert picture_prompt("Bay two is dark.", place="Bay two") == (
        f"{STYLE} Bay two is dark. {NO_TEXT}"
    )


def test_a_pack_s_look_follows_the_house_style() -> None:
    got = picture_prompt("The hatch.", look=" Frost on\n steel. ")
    assert got == f"{STYLE} Frost on steel. The hatch. {NO_TEXT}"
    assert picture_prompt("The hatch.", look="  ") == f"{STYLE} The hatch. {NO_TEXT}"


def test_the_people_named_are_painted_from_their_looks() -> None:
    looks = {
        "Morgan Tanner": "Fifty, long blonde hair, a parrot on her shoulder.",
        "Tate Winchester": "Thick-chested, shaved head, gray beard. " + "Scarred. " * 60,
        "Dalglee Hahsh": "A short amphibian with blue-gray skin and yellow stripes.",
        "Nova Vasquez": "Lean, dark hair in a knot.",
    }
    got = picture_prompt("Morgan holds the raft while Tate covers the door.", people=looks)
    assert "Morgan Tanner: Fifty, long blonde hair" in got
    assert "Tate Winchester: Thick-chested" in got
    # Nobody unnamed, and a long look cut short.
    assert "Hahsh" not in got and "Nova" not in got
    assert len(got.split("Tate Winchester: ")[1].split(f" {NO_TEXT}")[0]) <= pictures.LOOK_MAX
    # A name inside another word is not that person; the place counts as seen.
    assert "Nova" not in picture_prompt("A supernova glares.", people=looks)
    assert "Dalglee Hahsh:" in picture_prompt("x", place="Hahsh's table", people=looks)
    many = {f"Person{i} Name": "Tall." for i in range(6)}
    named = picture_prompt(" ".join(many), people=many)
    assert named.count(": Tall.") == pictures.PEOPLE_MAX


def test_what_a_narration_shows_drops_talk_questions_and_notices() -> None:
    said = (
        'Hahsh slides a chit across the table. "Air/raft at the north pad in one hour."'
        " \u201cThree hours up.\u201d The strip lights buzz. Nova, do you volunteer?"
    )
    assert pictures.visible(said) == "Hahsh slides a chit across the table. The strip lights buzz."
    assert pictures.visible("(The session ends here, at its budget. Resume to play on.)") == ""
    assert pictures.visible('"Only talk."') == ""


@dataclass
class LookStore:
    characters: dict[int, Any] = field(default_factory=dict)
    npcs: list[Any] = field(default_factory=list)

    async def character(self, ctx: SessionContext, number: int) -> Any:
        return self.characters.get(number)

    async def notes(self, ctx: SessionContext, campaign: int, kind: str | None = None) -> Any:
        assert kind == "npc"
        return self.npcs


async def test_the_look_book_holds_the_crew_and_the_people_the_table_has_seen() -> None:
    @dataclass
    class Char:
        story: dict[str, Any]

    @dataclass
    class Note:
        visibility: str
        body: dict[str, Any]

    store = LookStore(
        characters={21: Char({"look": "Thin, gray hair."}), 22: Char({"history": "x"})},
        npcs=[
            Note("table", {"name": "Haris", "known": "Bald, a torn ear.", "look": "Bald."}),
            Note("table", {"name": "Hahsh", "known": "Blue-gray, striped."}),
            Note("gm", {"name": "Secret", "known": "Hidden."}),
        ],
    )
    state = {
        "seats": [
            {"seat": "gm"},
            {"seat": "s1", "character_id": 21, "sheet": {"name": "Gort"}},
            {"seat": "s2", "character_id": 22, "sheet": {"name": "Nova"}},
            {"seat": "s3", "character_id": 99, "sheet": {"name": "Gone"}},
        ]
    }
    book = await pictures.look_book(store, CTX, 7, state)  # type: ignore[arg-type]
    assert book == {"Gort": "Thin, gray hair.", "Haris": "Bald.", "Hahsh": "Blue-gray, striped."}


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
    assert row["status"] == "ready" and row["at"] == 4
    assert row["prompt"].startswith(f"{STYLE} Dock Dust.")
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


async def test_a_box_with_only_the_hd_klein_still_paints() -> None:
    """The owner removed the 4B: pictures go on with the 9B rather than switching off."""
    p = painter(FakeRender(installed_=False, hd_installed=True), FakeStore(), FakeBlobs())
    assert p.available()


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


@dataclass
class Shown:
    at: int
    status: str
    image_key: str | None
    source: str = "moment"


def face(blobs: FakeBlobs, color: tuple[int, int, int]) -> str:
    out = io.BytesIO()
    Image.new("RGB", (40, 40), color).save(out, format="PNG")
    key = f"{len(blobs.kept) + 100:064x}"
    blobs.kept[key] = out.getvalue()
    return key


async def test_the_crew_in_view_are_painted_against_their_portraits_on_a_blank_place() -> None:
    render, store, blobs, faces = (
        FakeRender(edit_installed=True),
        FakeStore(),
        FakeBlobs(),
        FakeBlobs(),
    )
    gort, nova = face(faces, (200, 0, 0)), face(faces, (0, 200, 0))
    book = {"Gort Sullivan": gort, "Nova Vasquez": nova, "Tate": face(faces, (0, 0, 200))}
    p = painter(render, store, blobs, faces)
    # A new scene: no earlier picture of the place, and only the two named are painted.
    number = await p.paint(
        CTX, 1, at=3, source="scene", words="Gort kneels while Nova keeps watch.", faces=book
    )
    await drain(p)
    assert render.asked == [] and len(render.edits) == 1
    edit = render.edits[0]
    assert edit["resolution"] == "tiny" and len(edit["extra_sources"]) == 2
    with Image.open(io.BytesIO(edit["source_bytes"])) as canvas:
        assert canvas.size == pictures.CANVAS
    colors = []
    for data in edit["extra_sources"]:
        with Image.open(io.BytesIO(data)) as one:
            colors.append(one.getpixel((5, 5)))
    assert colors == [(200, 0, 0), (0, 200, 0)]
    prompt = store.rows[number]["prompt"]
    assert prompt.startswith("Replace image 1 entirely with a new picture.")
    assert "Gort Sullivan is the person in image 2." in prompt
    assert "Nova Vasquez is the person in image 3." in prompt and "Tate" not in prompt
    assert prompt.endswith(NO_TEXT) and store.rows[number]["status"] == "ready"


async def test_a_moment_shows_its_place_again_and_three_faces_share_two_images() -> None:
    render, store, blobs, faces = (
        FakeRender(edit_installed=True),
        FakeStore(),
        FakeBlobs(),
        FakeBlobs(),
    )
    room = await blobs.put(png(96, 56))
    old = await blobs.put(png(10, 10))
    store.painted = [
        Shown(2, "ready", old),  # before this scene began
        Shown(4, "ready", await blobs.put(png(20, 20))),  # under words since taken back
        Shown(5, "ready", room),  # the scene's first picture still standing
        Shown(6, "ready", await blobs.put(png(30, 30))),  # a later one: drift would build on it
        Shown(9, "ready", await blobs.put(png())),  # after the line painted
    ]
    book = {n: face(faces, (i * 60, 0, 0)) for i, n in enumerate(["Ana", "Bo", "Cy"])}
    p = painter(render, store, blobs, faces)
    number = await p.paint(
        CTX,
        1,
        at=7,
        source="moment",
        words="Ana, Bo and Cy argue.",
        faces=book,
        scene_from=4,
        hidden={4},
    )
    await drain(p)
    edit = render.edits[0]
    with Image.open(io.BytesIO(edit["source_bytes"])) as shown:
        assert shown.size == (96, 56)
    pair, single = edit["extra_sources"]
    with Image.open(io.BytesIO(pair)) as sheet:
        assert sheet.size == (2 * pictures.FACE_SIDE, pictures.FACE_SIDE)
        assert sheet.getpixel((10, 10)) == (0, 0, 0) and sheet.getpixel((400, 10)) == (60, 0, 0)
    with Image.open(io.BytesIO(single)) as cy:
        assert cy.getpixel((5, 5)) == (120, 0, 0)
    prompt = store.rows[number]["prompt"]
    assert prompt.startswith("Image 1 shows the place: paint a new picture of the same place")
    assert "Ana is on the left in image 2, Bo on the right." in prompt
    assert "Cy is the person in image 3." in prompt


async def test_a_place_already_painted_is_shown_again_with_nobody_named() -> None:
    render, store, blobs = FakeRender(edit_installed=True), FakeStore(), FakeBlobs()
    room = await blobs.put(png(96, 56))
    store.painted = [Shown(1, "ready", room)]
    p = painter(render, store, blobs)
    await p.paint(CTX, 1, at=3, source="asked", words="The hold.", scene_from=0)
    await drain(p)
    with Image.open(io.BytesIO(render.edits[0]["source_bytes"])) as shown:
        assert shown.size == (96, 56)
    assert render.edits[0]["extra_sources"] == []


@pytest.mark.parametrize("case", ["no edit model", "no portraits", "nobody", "store fault"])
async def test_a_picture_paints_plain_when_it_has_nothing_to_paint_against(case: str) -> None:
    render = FakeRender(edit_installed=case != "no edit model")
    store, blobs, faces = FakeStore(), FakeBlobs(), FakeBlobs()
    book = {"Gort": face(faces, (1, 2, 3))}
    if case == "store fault":

        async def broken(ctx: SessionContext, game: int, **_: Any) -> list[Any]:
            raise RuntimeError("db")

        store.scene_pictures = broken  # type: ignore[method-assign]
    p = painter(render, store, blobs, None if case == "no portraits" else faces)
    words = "The hold is empty." if case == "nobody" else "Gort waits."
    number = await p.paint(CTX, 1, at=3, source="moment", words=words, faces=book, scene_from=0)
    await drain(p)
    if case == "store fault":
        # The room unread, the face named still goes, over a blank canvas.
        assert render.asked == [] and len(render.edits[0]["extra_sources"]) == 1
        return
    assert render.edits == [] and len(render.asked) == 1
    assert store.rows[number]["prompt"] == render.asked[0]["prompt"]


@pytest.mark.parametrize("fault", ["gone", "store", "damaged", "damaged pair"])
async def test_a_portrait_gone_or_damaged_since_the_ask_paints_the_plain_picture(
    fault: str,
) -> None:
    render, store, blobs, faces = (
        FakeRender(edit_installed=True),
        FakeStore(),
        FakeBlobs(),
        FakeBlobs(),
    )
    p = painter(render, store, blobs, faces)
    book = {"Gort": face(faces, (1, 2, 3)), "Nova": face(faces, (4, 5, 6)), "Tate": "f" * 64}
    faces.kept["f" * 64] = b"not a picture"
    if fault in ("gone", "store"):
        error = FileNotFoundError("x") if fault == "gone" else KeyError("x")

        async def broken(sha256: str) -> bytes:
            raise error

        faces.get = broken  # type: ignore[method-assign]
    words = "Gort, Nova and Tate wait." if fault == "damaged pair" else "Tate waits."
    if fault == "damaged pair":
        book = {"Tate": "f" * 64, "Gort": book["Gort"], "Nova": book["Nova"]}
    number = await p.paint(CTX, 1, at=0, source="scene", words=words, faces=book)
    await drain(p)
    assert render.edits == [] and render.asked[0]["prompt"].startswith(STYLE)
    # The row keeps what was painted, not the edit it was asked as.
    assert store.rows[number]["status"] == "ready"
    assert store.rows[number]["prompt"] == render.asked[0]["prompt"]


async def test_an_edit_model_gone_since_the_ask_paints_the_plain_picture() -> None:
    render = FakeRender(edit_installed=True)
    store, blobs, faces = FakeStore(), FakeBlobs(), FakeBlobs()

    async def gone(**kw: Any) -> tuple[bytes, Any]:
        raise ModelNotInstalledError("Download it.")

    render.render_edit = gone  # type: ignore[method-assign]
    p = painter(render, store, blobs, faces)
    book = {"Gort": face(faces, (1, 1, 1))}
    number = await p.paint(CTX, 1, at=0, source="scene", words="Gort waits.", faces=book)
    await drain(p)
    assert len(render.asked) == 1 and store.rows[number]["status"] == "ready"


async def test_a_failed_edit_says_why_on_the_picture() -> None:
    render = FakeRender(edit_installed=True, error=ImageGenError("dead"))
    store, blobs, faces = FakeStore(), FakeBlobs(), FakeBlobs()
    p = painter(render, store, blobs, faces)
    number = await p.paint(
        CTX, 1, at=0, source="scene", words="Gort waits.", faces={"Gort": face(faces, (1, 1, 1))}
    )
    await drain(p)
    assert len(render.edits) == 1 and render.asked == []
    assert store.rows[number]["status"] == "failed"
    assert store.rows[number]["reason"] == "The image model did not respond."


async def test_a_face_is_sent_only_for_who_the_prompt_still_names() -> None:
    render, store, blobs, faces = (
        FakeRender(edit_installed=True),
        FakeStore(),
        FakeBlobs(),
        FakeBlobs(),
    )
    p = painter(render, store, blobs, faces)
    words = "The hold. " * (WORDS_MAX // 10) + "Gort waits."
    gort = {"Gort": face(faces, (1, 1, 1))}
    await p.paint(CTX, 1, at=0, source="scene", words=words, faces=gort)
    await drain(p)
    place = "A long dock. " * (pictures.PLACE_MAX // 13) + "Gort stands here."
    await p.paint(CTX, 1, at=1, source="moment", words="Dust.", place=place, faces=gort)
    await drain(p)
    assert render.edits == [] and len(render.asked) == 2


async def test_the_pack_s_look_is_in_the_prompt_painted_and_stored() -> None:
    render, store = FakeRender(), FakeStore()
    p = painter(render, store, FakeBlobs(), FakeBlobs())
    await p.paint(CTX, 1, at=0, source="scene", words="The hold.", look="Frost on steel.")
    await drain(p)
    want = f"{STYLE} Frost on steel. The hold. {NO_TEXT}"
    assert render.asked[0]["prompt"] == want
    assert list(store.rows.values())[0]["prompt"] == want
    # A look past its cap (a caller that skipped the pack's parse) is still cut.
    assert len(picture_prompt("", look="x" * 900)) == len(STYLE) + 1 + ART_LOOK_MAX + 1 + len(
        NO_TEXT
    )


async def test_the_face_book_holds_each_seated_character_s_portrait() -> None:
    @dataclass
    class Char:
        portrait_key: str | None

    @dataclass
    class Faces:
        chars: dict[int, Char]

        async def character(self, ctx: SessionContext, number: int) -> Char | None:
            return self.chars.get(number)

    store = Faces({21: Char("a" * 64), 22: Char(None), 23: Char("../../etc/passwd")})
    state = {
        "seats": [
            {"seat": "gm"},
            {"seat": "s1", "character_id": 21, "sheet": {"name": "Gort"}},
            {"seat": "s2", "character_id": 22, "sheet": {"name": "Nova"}},
            {"seat": "s3", "character_id": 99, "sheet": {"name": "Gone"}},
            {"seat": "s4", "character_id": 23, "sheet": {"name": "Odd"}},
        ]
    }
    assert await pictures.face_book(store, CTX, state) == {"Gort": "a" * 64}  # type: ignore[arg-type]


def test_a_scene_starts_at_its_framing() -> None:
    lines = [{"t": "narration"}, {"t": "scene"}, {"t": "narration"}, {"t": "scene"}, {"t": "x"}]
    assert pictures.scene_start(lines, 4) == 3
    assert pictures.scene_start(lines, 2) == 1
    assert pictures.scene_start(lines, 0) is None
    assert pictures.scene_start([], 5) is None


def packed(**art: Any) -> Setting:
    built = load_settings()["kestrel_reach"]
    return replace(built, id="station", art=Art(**art))


STATION = packed(
    look="Frost on steel.",
    mood=(ArtPiece("feel", "A frozen corridor under failing lights."),),
    places=(
        ArtPiece("hub", "The hub, a ring of dead screens.", "The hub", "act_one"),
        ArtPiece("dock", "A docking bay open to the dark.", "The dock"),
    ),
)


def test_a_pack_s_art_is_painted_from_its_words_in_its_look() -> None:
    got = pictures.art_pieces(STATION)
    assert [(k, p) for k, p, _ in got] == [("mood", "feel"), ("place", "hub"), ("place", "dock")]
    assert got[1][2] == f"{STYLE} Frost on steel. The hub, a ring of dead screens. {NO_TEXT}"
    # The GM is offered this chapter's places and those in none.
    assert [p.id for p in pictures.art_places(STATION, "act_one")] == ["hub", "dock"]
    assert [p.id for p in pictures.art_places(STATION, "act_two")] == ["dock"]


async def test_a_pack_s_art_paints_once_on_the_hd_model_and_repaints_what_changed() -> None:
    render, store, art = FakeRender(hd_installed=True), FakeStore(), FakeBlobs()
    p = painter(render, store, FakeBlobs(), art=art)
    await p.load_art(CTX, STATION)
    await p._art_task  # type: ignore[misc]
    assert [a.get("model") for a in render.asked] == [GEN_HD_MODEL] * 3
    rows = await store.pack_art(CTX, "station")
    assert {r.status for r in rows} == {"ready"} and len(art.kept) == 3
    # The same art again is not synced or painted again in this process.
    await p.load_art(CTX, STATION)
    assert p._art_task.done() and len(render.asked) == 3  # type: ignore[union-attr]
    # Changed words repaint that piece alone, and its old picture is let go.
    hub = next(r for r in rows if r.piece == "hub")
    moved = replace(
        STATION,
        art=replace(STATION.art, places=(ArtPiece("hub", "The hub, burning.", "The hub"),)),
    )
    await p.load_art(CTX, moved)
    await p._art_task  # type: ignore[misc]
    assert len(render.asked) == 4 and "burning" in render.asked[-1]["prompt"]
    assert hub.image_key in art.deleted
    assert [r.piece for r in await store.pack_art(CTX, "station")] == ["feel", "hub"]


async def test_pack_art_waits_for_the_model_and_keeps_a_failure() -> None:
    render, store, art = FakeRender(installed_=False), FakeStore(), FakeBlobs()
    p = painter(render, store, FakeBlobs(), art=art)
    # Without a model nothing is synced or painted, so no turn pays for it.
    await p.load_art(CTX, STATION)
    assert p._art_task is None and store.art == {} and "station" not in p._art_synced
    # With the model here, the next load paints it, on the standard klein without the HD one.
    render.installed_ = True
    render.error = NoRoomError("No room beside the model.")
    await p.load_art(CTX, STATION)
    await p._art_task  # type: ignore[misc]
    # Blank is the standard klein, or the HD when the owner switched it off or removed it.
    assert {a.get("model") for a in render.asked} == {None} and len(render.asked) == 3
    failed = list(store.art.values())
    assert {r.status for r in failed} == {"failed"} and failed[0].reason
    assert art.kept == {}
    # A failure is tried again by the next load (a game's turn), not only a forced one.
    render.error = None
    await p.load_art(CTX, STATION)
    await p._art_task  # type: ignore[misc]
    assert {r.status for r in store.art.values()} == {"ready"}
    # Painted, it is not synced again.
    await p.load_art(CTX, STATION)
    assert len(render.asked) == 6


async def test_the_hd_model_without_room_falls_back_to_the_standard_one() -> None:
    @dataclass
    class Crowded(FakeRender):
        async def render_generate(self, **kw: Any) -> tuple[bytes, Any, Any]:
            if kw.get("model") == GEN_HD_MODEL:
                self.asked.append(kw)
                raise NoRoomError("No room for the 9B.")
            return await super().render_generate(**kw)

    render, store = Crowded(hd_installed=True), FakeStore()
    p = painter(render, store, FakeBlobs(), art=FakeBlobs())
    await p.load_art(CTX, packed(mood=(ArtPiece("feel", "Cold."),)))
    await p._art_task  # type: ignore[misc]
    assert [a.get("model") for a in render.asked] == [GEN_HD_MODEL, None]
    assert {r.status for r in store.art.values()} == {"ready"}


async def test_a_removed_pack_s_art_is_let_go() -> None:
    render, store, art = FakeRender(), FakeStore(), FakeBlobs()
    p = painter(render, store, FakeBlobs(), art=art)
    await p.load_art(CTX, STATION)
    await p._art_task  # type: ignore[misc]
    await p.drop_art(CTX, "station")
    assert store.art == {} and art.kept == {} and len(art.deleted) == 3
    assert "station" not in p._art_synced


async def test_no_art_store_or_an_unreadable_one_paints_nothing() -> None:
    render, store = FakeRender(), FakeStore()
    await painter(render, store, FakeBlobs()).load_art(CTX, STATION)
    assert store.art == {}
    p = painter(render, store, FakeBlobs(), art=FakeBlobs())
    await p.load_art(CTX, STATION)
    store.art_broken = True
    await p._art_task  # type: ignore[misc]
    assert render.asked == [] and "station" not in p._art_synced


def ready_art(store: FakeStore, art: FakeBlobs, *pieces: tuple[str, str]) -> None:
    for kind, piece in pieces:
        n = len(art.kept)
        key = f"{n + 100:064x}"
        art.kept[key] = png(64 + n, 32)
        store.art[("station", kind, piece)] = ArtRow(
            "station", kind, piece, "x", "ready", key, None
        )


async def test_a_scene_at_a_pack_place_starts_from_its_picture_in_the_pack_s_mood() -> None:
    render, store, art, faces = (
        FakeRender(edit_installed=True),
        FakeStore(),
        FakeBlobs(),
        FakeBlobs(),
    )
    ready_art(store, art, ("place", "hub"), ("mood", "feel"))
    place_png, mood_png = art.kept[f"{100:064x}"], art.kept[f"{101:064x}"]
    p = painter(render, store, FakeBlobs(), faces, art=art)
    gort = {"Gort": face(faces, (1, 1, 1))}
    await p.paint(
        CTX,
        1,
        at=0,
        source="scene",
        words="Gort waits.",
        faces=gort,
        pack="station",
        art_place=pictures.place_token("station", "hub", "x"),
    )
    await drain(p)
    edit = render.edits[0]
    # The place first, then the face, then the mood, each read from its own store.
    assert len(edit["extra_sources"]) == 2
    assert edit["source_bytes"] == pictures._png(place_png)
    assert edit["extra_sources"][-1] == pictures._png(mood_png)
    assert edit["prompt"].startswith("Image 1 shows the place: paint a new picture")
    assert "Gort is the person in image 2." in edit["prompt"]
    assert "Match the colors, light and mood of image 3, not what is in it." in edit["prompt"]
    # No free image for the mood with three faces; and nowhere but the place asked.
    three = {n: face(faces, (i, i, i)) for i, n in enumerate(["Ann", "Bo", "Cy"])}
    await p.paint(
        CTX,
        1,
        at=1,
        source="moment",
        words="Ann, Bo and Cy.",
        faces=three,
        pack="station",
        art_place=pictures.place_token("station", "dock", "x"),
    )
    await drain(p)
    second = render.edits[1]["prompt"]
    assert "mood" not in second and second.startswith("Replace image 1 entirely")
    # The mood alone still makes it an edit, over a blank canvas.
    await p.paint(CTX, 1, at=2, source="moment", words="An empty hall.", pack="station")
    await drain(p)
    assert "image 2, not what is in it" in render.edits[2]["prompt"]
    # A pack whose art can't be read paints plain.
    store.art_broken = True
    await p.paint(CTX, 1, at=3, source="moment", words="An empty hall.", pack="station")
    await drain(p)
    assert len(render.edits) == 3 and len(render.asked) == 1


def test_the_reference_prompt_names_the_mood_image_after_the_faces() -> None:
    got = reference_prompt("P.", room=True, faces=[["A"]], mood=True)
    assert "mood of image 3" in got and "A is the person in image 2." in got


async def test_a_piece_that_always_fails_stops_being_retried_by_turns() -> None:
    render, store = FakeRender(error=ImageGenError("down")), FakeStore()
    p = painter(render, store, FakeBlobs(), art=FakeBlobs())
    feel = packed(mood=(ArtPiece("feel", "Cold."),))
    for _ in range(pictures.ART_TRIES + 2):
        await p.load_art(CTX, feel)
        if p._art_task is not None:
            await p._art_task
    assert len(render.asked) == pictures.ART_TRIES
    # Only a forced load (the debug repaint) tries it again.
    await p.load_art(CTX, feel, force=True)
    await p._art_task  # type: ignore[misc]
    assert len(render.asked) == pictures.ART_TRIES + 1


async def test_no_art_is_painted_once_the_box_is_stopping() -> None:
    render, store = FakeRender(), FakeStore()
    p = painter(render, store, FakeBlobs(), art=FakeBlobs())
    await p.shutdown()
    await p.load_art(CTX, STATION)
    assert p._art_task is None and render.asked == []
