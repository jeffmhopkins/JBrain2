"""The owner's own themes (Device settings → Theme; DESIGN.md "Theming").

A theme is twelve colors and, optionally, a chat background; the app derives every tint,
scrim and light-theme word color from the twelve, so the server stores and checks only
those. The list rides one app.settings key (owner-only RLS) so a theme made on one phone
shows on the others; the built-in themes live in the frontend and are never stored. Which
theme a phone wears stays on that phone.

Writes go one theme at a time (PUT and DELETE /themes/{id}), so two phones editing
different themes never undo each other: a whole-list write would put back whatever the
other phone had deleted, or drop what it had just added. A background's pictures are only
added and removed by their own routes here (theme_store.py says why).
"""

from typing import Annotated, cast

import structlog
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.datastructures import UploadFile as StarletteUploadFile

from jbrain.api.deps import PrincipalDep, owner_only
from jbrain.api.images import sniff_image_type
from jbrain.api.notes import ctx_for
from jbrain.llm import LlmRouter
from jbrain.theme_backgrounds import (
    PHOTO_MAX_BYTES,
    BackgroundPainter,
    Busy,
    NotAvailable,
)
from jbrain.theme_ideas import suggest
from jbrain.theme_series import Palette, Vary, series
from jbrain.theme_store import (
    COUNT_MAX,
    ID_PATTERN,
    IDEA_MAX,
    IMAGE_ID_PATTERN,
    MAX_THEMES,
    VIEW_PATTERN,
    NoSuchTheme,
    Size,
    ThemeBody,
    Themes,
    ThemeStore,
    TooManyThemes,
)

log = structlog.get_logger(__name__)
router = APIRouter(dependencies=[Depends(owner_only)])
# The multipart framing around the photo itself.
_FORM_SLACK = 64 * 1024


def get_theme_store(request: Request) -> ThemeStore:
    # One store per app, so its lock covers every request; made on first use so an app built
    # without the lifespan (unit tests) still gets one over whatever settings store it has.
    state = request.app.state
    store = getattr(state, "theme_store", None)
    if store is None:
        store = ThemeStore(lambda: state.settings_store)
        state.theme_store = store
    return store


def get_painter(request: Request) -> BackgroundPainter | None:
    return getattr(request.app.state, "theme_painter", None)


ThemeStoreDep = Annotated[ThemeStore, Depends(get_theme_store)]
PainterDep = Annotated[BackgroundPainter | None, Depends(get_painter)]
ThemeId = Annotated[str, Path(pattern=ID_PATTERN)]
ImageId = Annotated[str, Path(pattern=IMAGE_ID_PATTERN)]


def _painter(painter: BackgroundPainter | None) -> BackgroundPainter:
    if painter is None:
        raise HTTPException(status_code=503, detail="pictures aren't set up on this box")
    return painter


@router.get("/themes")
async def read_themes(principal: PrincipalDep, store: ThemeStoreDep) -> Themes:
    return Themes(themes=await store.themes(ctx_for(principal)))


@router.put("/themes/{theme_id}")
async def write_theme(
    theme_id: ThemeId, body: ThemeBody, principal: PrincipalDep, store: ThemeStoreDep
) -> Themes:
    """Add or replace one theme; the others stay exactly as stored."""
    try:
        return Themes(themes=await store.put(ctx_for(principal), theme_id, body))
    except TooManyThemes:
        raise HTTPException(status_code=409, detail=f"at most {MAX_THEMES} themes") from None


@router.delete("/themes/{theme_id}")
async def delete_theme(
    theme_id: ThemeId, principal: PrincipalDep, store: ThemeStoreDep, painter: PainterDep
) -> Themes:
    """Remove one theme. Removing one that is already gone succeeds: another phone got there."""
    themes, held = await store.delete(ctx_for(principal), theme_id)
    if painter is not None:
        await painter.stop(theme_id)
        await painter.forget(held)
    return Themes(themes=themes)


@router.delete("/themes/{theme_id}/background")
async def remove_background(
    theme_id: ThemeId, principal: PrincipalDep, store: ThemeStoreDep, painter: PainterDep
) -> Themes:
    """Back to the plain background color: the settings go, and every picture with them. A
    chat that wore one goes plain too, so nothing keeps the pictures."""
    ctx = ctx_for(principal)
    held = await store.clear_background(ctx, theme_id)
    if painter is not None:
        await painter.stop(theme_id)
        await painter.forget(held)
    return Themes(themes=await store.themes(ctx))


class GenerateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idea: str = Field(min_length=1, max_length=IDEA_MAX)
    count: int = Field(ge=1, le=COUNT_MAX)
    size: Size | None = None
    vary: Vary = "none"
    palette: Palette = "wheel"


class JobOut(BaseModel):
    id: str
    theme_id: str
    count: int
    made: int
    failed: int
    state: str
    error: str
    nightly: bool


class Jobs(BaseModel):
    # Whether pictures can be made on this box at all (an image model is set up).
    available: bool
    jobs: list[JobOut]


async def _jobs(painter: BackgroundPainter | None) -> Jobs:
    if painter is None:
        return Jobs(available=False, jobs=[])
    return Jobs(
        available=painter.available(),
        jobs=[
            JobOut(
                id=j.id,
                theme_id=j.theme_id,
                count=j.count,
                made=len(j.made),
                failed=j.failed,
                state=j.state,
                error=j.error,
                nightly=j.replace,
            )
            for j in await painter.jobs()
        ],
    )


@router.get("/themes/backgrounds/jobs")
async def read_jobs(painter: PainterDep) -> Jobs:
    return await _jobs(painter)


@router.post("/themes/{theme_id}/background/generate", status_code=202)
async def generate(
    theme_id: ThemeId,
    body: GenerateBody,
    principal: PrincipalDep,
    store: ThemeStoreDep,
    painter: PainterDep,
) -> Jobs:
    """Start making `count` pictures from `idea`, added to the theme's set as each lands. The
    chat goes on meanwhile; GET /themes/backgrounds/jobs says how far it got."""
    p = _painter(painter)
    theme = next((t for t in await store.themes(ctx_for(principal)) if t.id == theme_id), None)
    if theme is None:
        raise HTTPException(status_code=404, detail="no such theme")
    plan = series(body.vary, body.count, palette=body.palette, colors=theme.colors)
    try:
        await p.start(
            theme_id,
            " ".join(body.idea.split()),
            body.count,
            body.size,
            takes=[t.phrase for t in plan],
        )
    except NotAvailable:
        raise HTTPException(
            status_code=409, detail="This box has no image model to make pictures with."
        ) from None
    except Busy:
        raise HTTPException(
            status_code=409,
            detail="A set is already being made. Try again once it's done.",
        ) from None
    return await _jobs(p)


@router.post("/themes/{theme_id}/background/photo")
async def add_photo(
    theme_id: ThemeId,
    request: Request,
    principal: PrincipalDep,
    store: ThemeStoreDep,
    painter: PainterDep,
    w: int | None = None,
    h: int | None = None,
) -> dict[str, str]:
    """Add one of the owner's photos to the theme's set, fitted to the phone (`w`×`h`). The
    form is read here, after the length and the theme are checked, so an oversized or stray
    upload is turned away before it is spooled to disk."""
    p = _painter(painter)
    try:
        size = Size(w=w, h=h) if w and h else None
    except ValueError:
        raise HTTPException(status_code=422, detail="bad screen size") from None
    declared = request.headers.get("content-length")
    if declared is None or not declared.isdigit():
        raise HTTPException(status_code=411, detail="a length is required")
    if int(declared) > PHOTO_MAX_BYTES + _FORM_SLACK:
        raise HTTPException(status_code=413, detail="photo too large")
    if all(t.id != theme_id for t in await store.themes(ctx_for(principal))):
        raise HTTPException(status_code=404, detail="no such theme")
    async with request.form(max_files=1, max_fields=1) as form:
        file = form.get("file")
        if not isinstance(file, StarletteUploadFile):
            raise HTTPException(status_code=422, detail="no file")
        data = await file.read(PHOTO_MAX_BYTES + 1)
    if len(data) > PHOTO_MAX_BYTES:
        raise HTTPException(status_code=413, detail="photo too large")
    # Sniffed from the bytes: the client's Content-Type is not trusted.
    if sniff_image_type(data[:16]) is None:
        raise HTTPException(status_code=415, detail="that isn't a photo")
    try:
        image_id = await p.add_photo(theme_id, data, size)
    except NoSuchTheme:
        raise HTTPException(status_code=404, detail="no such theme") from None
    except (OSError, ValueError) as e:
        # Pillow refuses a broken file with OSError; too many pixels is ValueError (fit()).
        raise HTTPException(status_code=415, detail="couldn't read that photo") from e
    return {"id": image_id}


@router.delete("/themes/{theme_id}/background/{image_id}")
async def remove_picture(
    theme_id: ThemeId,
    image_id: ImageId,
    principal: PrincipalDep,
    store: ThemeStoreDep,
    painter: PainterDep,
) -> Themes:
    """Take one picture out of the set, and off every conversation wearing it: removing one
    says it isn't liked, so those chats move on to the set's next."""
    p = _painter(painter)
    try:
        await p.remove(theme_id, image_id)
    except NoSuchTheme:
        raise HTTPException(status_code=404, detail="no such theme") from None
    return Themes(themes=await store.themes(ctx_for(principal)))


class TakeOut(BaseModel):
    label: str
    hue: int | None


class Series(BaseModel):
    takes: list[TakeOut]


@router.get("/themes/{theme_id}/background/series")
async def read_series(
    theme_id: ThemeId,
    principal: PrincipalDep,
    store: ThemeStoreDep,
    count: Annotated[int, Query(ge=1, le=COUNT_MAX)] = 4,
    vary: Vary = "color",
    palette: Palette = "wheel",
) -> Series:
    """How a set of `count` would differ, picture by picture, for the phone to show before
    it's made. The same plan generate draws from."""
    theme = next((t for t in await store.themes(ctx_for(principal)) if t.id == theme_id), None)
    if theme is None:
        raise HTTPException(status_code=404, detail="no such theme")
    plan = series(vary, count, palette=palette, colors=theme.colors)
    return Series(takes=[TakeOut(label=t.label, hue=t.hue) for t in plan])


class Idea(BaseModel):
    # None for a photo: it wasn't made from an idea.
    idea: str | None


@router.get("/themes/{theme_id}/background/{image_id}/idea")
async def read_idea(theme_id: ThemeId, image_id: ImageId, painter: PainterDep) -> Idea:
    """The idea one of the theme's pictures was made from, to make more like it."""
    try:
        return Idea(idea=await _painter(painter).idea_for(theme_id, image_id))
    except NoSuchTheme:
        raise HTTPException(status_code=404, detail="no such picture") from None


class IdeasBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The idea being written, so one suggestion can be a variation of it.
    draft: str = Field(default="", max_length=IDEA_MAX)


class Ideas(BaseModel):
    ideas: list[str]


@router.post("/themes/{theme_id}/background/ideas")
async def suggest_ideas(
    theme_id: ThemeId,
    body: IdeasBody,
    request: Request,
    principal: PrincipalDep,
    store: ThemeStoreDep,
) -> Ideas:
    """Three ideas for this theme's pictures, from its colors and the owner's earlier ideas."""
    themes = await store.themes(ctx_for(principal))
    theme = next((t for t in themes if t.id == theme_id), None)
    if theme is None:
        raise HTTPException(status_code=404, detail="no such theme")
    earlier = [t.background.idea for t in themes if t.background and t.background.idea]
    try:
        llm = cast(LlmRouter, request.app.state.llm_router)
        ideas = await suggest(llm, theme.colors, body.draft, earlier)
    except Exception as e:  # noqa: BLE001 - the router's typed refusals and faults alike
        log.warning("themes.ideas_failed", error=repr(e))
        ideas = []
    if not ideas:
        raise HTTPException(status_code=503, detail="Couldn't think of ideas right now.")
    return Ideas(ideas=ideas)


class PickBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    # The surface the chat is on, so a new pick skips what it had lately.
    view: str | None = Field(default=None, pattern=VIEW_PATTERN)


class Pick(BaseModel):
    image_id: str | None


@router.post("/themes/{theme_id}/background/pick")
async def pick(
    theme_id: ThemeId, body: PickBody, principal: PrincipalDep, store: ThemeStoreDep
) -> Pick:
    """The picture this conversation wears: the one it was given, or the theme's next, so
    every open chat has its own and keeps it."""
    image = await store.pick(ctx_for(principal), theme_id, body.session_id, body.view)
    return Pick(image_id=image)


class ShuffleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str | None = Field(
        default=None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$"
    )
    # The picture this phone shows, which may not be the box's yet (a first pick in flight,
    # or another phone's shuffle): the new one is never it either.
    showing: str | None = Field(default=None, pattern=IMAGE_ID_PATTERN)
    view: str | None = Field(default=None, pattern=VIEW_PATTERN)


@router.post("/themes/{theme_id}/background/shuffle")
async def shuffle(
    theme_id: ThemeId, body: ShuffleBody, principal: PrincipalDep, store: ThemeStoreDep
) -> Pick:
    """Another picture from the set for this conversation, at random (long-press on the
    chat's background); with no session, for the next new chat."""
    image = await store.shuffle(
        ctx_for(principal), theme_id, body.session_id, body.showing, body.view
    )
    return Pick(image_id=image)


class StandInBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    view: str = Field(pattern=VIEW_PATTERN)


@router.post("/themes/{theme_id}/background/stand-in")
async def stand_in(
    theme_id: ThemeId, body: StandInBody, principal: PrincipalDep, store: ThemeStoreDep
) -> Pick:
    """The picture a chat not saved yet shows on this view, and gets on its first message."""
    return Pick(image_id=await store.stand_in(ctx_for(principal), theme_id, body.view))


@router.get("/themes/backgrounds/picks")
async def picks(principal: PrincipalDep, store: ThemeStoreDep) -> dict[str, str]:
    """Every conversation's picture, as {"<theme id>/<session id>": image id}."""
    return await store.picks(ctx_for(principal))
