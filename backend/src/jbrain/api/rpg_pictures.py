"""A game's scene pictures (`rpg/pictures.py`): owner-only, under `/api/rpg`, with the same
routes under `/api/debug/rpg` for a debug token (owner rule 10: no terminal to check one).

- `GET /games/{game}/pictures`: whether the box can paint, the game's switch, and every
  picture with the transcript line it shows under. The play screen polls it beside the game.
- `PUT /games/{game}/pictures/on`: the game's switch. Takes effect on the GM's next turn
  without waiting out the one in flight.
- `POST /games/{game}/pictures`: the owner's "Picture this": his words, or else the GM's
  newest narration, painted under the newest line. 202 with the painting row.
- `GET /games/{game}/pictures/{picture}/image`: the WebP, immutable once painted.
"""

from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any, cast

import structlog
from fastapi import APIRouter, Depends, HTTPException, Path, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, StrictBool

from jbrain.api.deps import DebugDep, OwnerDep
from jbrain.db.session import SessionContext
from jbrain.rpg.campaign import NotFoundError
from jbrain.rpg.pictures import (
    PictureBusyError,
    PicturesUnavailableError,
    ScenePainter,
    face_book,
    look_book,
    place_token,
    scene_start,
    visible,
)
from jbrain.rpg.setting import Setting
from jbrain.rpg.store import ArtRow, PictureRow, SqlRpg
from jbrain.rpg.table import taken_back

log = structlog.get_logger()

router = APIRouter(prefix="/rpg", tags=["rpg"])
debug_router = APIRouter(prefix="/debug/rpg")

_DEBUG_OWNER = SessionContext(principal_id="debug-console", principal_kind="owner")
Id = Annotated[int, Path(ge=1, le=2**63 - 1)]
# A painted picture never changes its bytes, and its URL names them.
_CACHE = "private, max-age=31536000, immutable"


class PictureOut(BaseModel):
    id: int
    at: int
    source: str
    status: str
    reason: str | None
    url: str | None
    created_at: datetime


class PicturesOut(BaseModel):
    available: bool
    on: bool
    painting: bool
    pictures: list[PictureOut]


class SwitchIn(BaseModel):
    on: StrictBool


class SwitchOut(BaseModel):
    on: bool


class AskIn(BaseModel):
    what: str = Field(default="", max_length=600)


def _painter(request: Request) -> ScenePainter:
    painter = getattr(request.app.state, "rpg_pictures", None)
    if painter is None:
        raise HTTPException(503, "The game isn't available on this box.")
    return cast(ScenePainter, painter)


def _store(request: Request) -> SqlRpg:
    store = getattr(request.app.state, "rpg", None)
    if store is None:
        raise HTTPException(503, "The game isn't available on this box.")
    return cast(SqlRpg, store)


def _library(request: Request) -> Any:
    return getattr(getattr(request.app.state, "rpg_campaigns", None), "library", None)


async def _pack(
    request: Request, ctx: SessionContext, store: SqlRpg, campaign_id: int
) -> Setting | None:
    """The game's pack, for its pictures' look and art (RPG_PACK_ART_PLAN.md), or None: a
    picture paints in the house style alone rather than not at all."""
    library = _library(request)
    if library is None:
        return None
    try:
        campaign = await store.campaign(ctx, campaign_id)
        got = None if campaign is None else await library.get(ctx, campaign.setting)
    except Exception:  # noqa: BLE001 — a picture paints without its pack's look
        log.warning("rpg.pack_look_failed", campaign=campaign_id, exc_info=True)
        return None
    return got if isinstance(got, Setting) else None


def picture_url(game: int, p: PictureRow) -> str | None:
    if p.status != "ready" or not p.image_key:
        return None
    return f"/api/rpg/games/{game}/pictures/{p.id}/image?v={p.image_key[:12]}"


def _out(game: int, p: PictureRow) -> PictureOut:
    return PictureOut(
        id=p.id,
        at=p.at,
        source=p.source,
        status=p.status,
        reason=p.reason,
        url=picture_url(game, p),
        created_at=p.created_at,
    )


def _asked_words(transcript: list[dict[str, Any]]) -> str:
    """What the GM's newest words still standing show: what "Picture this" means with nothing
    typed. A runner's notice or a line that is all talk shows nothing, so the one before it is
    painted instead (on the box the budget notice was painted as flowers, 2026-12-14)."""
    gone = taken_back(transcript)
    for i in range(len(transcript) - 1, -1, -1):
        e = transcript[i]
        if i not in gone and e.get("t") == "narration" and e.get("seat") == "gm":
            seen = visible(str(e.get("text") or ""))
            if seen:
                return seen
    return ""


def _routes(r: APIRouter, who: Callable[..., SessionContext], debug: bool) -> None:
    def note(request: Request, text: str) -> None:
        if debug:
            request.state.debug_detail = f"rpg pictures {text}"

    @r.get("/games/{game}/pictures")
    async def list_pictures(
        request: Request, ctx: Annotated[SessionContext, Depends(who)], game: Id
    ) -> PicturesOut:
        note(request, f"list {game}")
        store, painter = _store(request), _painter(request)
        row = await store.game(ctx, game)
        if row is None:
            raise HTTPException(404, "There is no such game.")
        # Rows first: a picture starting between the two reads is then already live.
        out = [_out(game, p) for p in await store.pictures(ctx, game)]
        live = painter.painting(game)
        if not live:
            # A row left painting with no render behind it (its finish failed to save) would
            # keep the screen polling for good; the boot sweep marks it failed in the store.
            for p in out:
                if p.status == "painting":
                    p.status, p.reason = "failed", "The picture was lost."
        return PicturesOut(
            available=painter.available(), on=row.pictures, painting=live, pictures=out
        )

    @r.put("/games/{game}/pictures/on")
    async def switch_pictures(
        request: Request, ctx: Annotated[SessionContext, Depends(who)], game: Id, body: SwitchIn
    ) -> SwitchOut:
        note(request, f"switch {game} on={body.on}")
        if not await _store(request).set_game_pictures(ctx, game, on=body.on):
            raise HTTPException(404, "There is no such game.")
        return SwitchOut(on=body.on)

    @r.post("/games/{game}/pictures", status_code=202)
    async def ask_picture(
        request: Request, ctx: Annotated[SessionContext, Depends(who)], game: Id, body: AskIn
    ) -> PictureOut:
        """Paint now, whatever the game's switch says: the switch is for the GM's own
        pictures, and an owner who asks for one wants it."""
        note(request, f"ask {game}")
        store, painter = _store(request), _painter(request)
        row = await store.game(ctx, game)
        if row is None:
            raise HTTPException(404, "There is no such game.")
        transcript = row.transcript or []
        words = body.what.strip() or _asked_words(transcript)
        if not words:
            raise HTTPException(422, "There is nothing to picture yet: the GM hasn't spoken.")
        scene = row.state.get("scene") or {}
        try:
            people = await look_book(store, ctx, row.campaign_id, row.state)
        except Exception:  # noqa: BLE001 — a picture paints without looks rather than not at all
            people = {}
        try:
            faces = await face_book(store, ctx, row.state)
        except Exception:  # noqa: BLE001 — a picture paints without faces rather than not at all
            faces = {}
        pack = await _pack(request, ctx, store, row.campaign_id)
        try:
            number = await painter.paint(
                ctx,
                game,
                at=max(0, len(transcript) - 1),
                source="asked",
                words=words,
                place=str(scene.get("look") or ""),
                people=people,
                faces=faces,
                # Words the owner typed may be somewhere else: not painted as this scene's place.
                scene_from=None
                if body.what.strip()
                else scene_start(transcript, len(transcript) - 1),
                hidden=taken_back(transcript),
                look=pack.look if pack is not None else "",
                pack=pack.id if pack is not None else "",
                # Words the owner typed may be elsewhere: not painted at the scene's pack place.
                art_place="" if body.what.strip() else str(scene.get("place") or ""),
            )
        except PictureBusyError as exc:
            raise HTTPException(409, str(exc)) from None
        except PicturesUnavailableError as exc:
            raise HTTPException(503, str(exc)) from None
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from None
        made = await store.picture(ctx, game, number)
        if made is None:
            raise HTTPException(404, "There is no such game.")
        return _out(game, made)

    @r.get("/games/{game}/pictures/{picture}/image")
    async def picture_image(
        request: Request,
        ctx: Annotated[SessionContext, Depends(who)],
        game: Id,
        picture: Id,
    ) -> FileResponse:
        note(request, f"image {game}/{picture}")
        found = await _store(request).picture(ctx, game, picture)
        if found is None or found.status != "ready" or not found.image_key:
            raise HTTPException(404, "no picture")
        path = _painter(request).blobs.path_for(found.image_key)
        if not path.is_file():
            raise HTTPException(404, "no picture")
        return FileResponse(
            path,
            media_type="image/webp",
            headers={
                "Cache-Control": _CACHE
                if request.query_params.get("v") == found.image_key[:12]
                else "private, no-cache"
            },
        )


def _owner_ctx(owner: OwnerDep) -> SessionContext:
    return SessionContext(principal_id=owner.id, principal_kind="owner")


def _debug_ctx(_p: DebugDep) -> SessionContext:
    return _DEBUG_OWNER


_routes(router, _owner_ctx, debug=False)
_routes(debug_router, _debug_ctx, debug=True)


class ArtPieceOut(BaseModel):
    kind: str
    piece: str
    status: str
    reason: str | None


PackId = Annotated[str, Path(pattern=r"^[a-z][a-z0-9_]{1,39}$")]


def _progress(rows: list[ArtRow]) -> list[ArtPieceOut]:
    # A place by its token, never its id: the id is the book's own words.
    return [
        ArtPieceOut(
            kind=r.kind,
            piece=place_token(r.pack, r.piece, r.prompt) if r.kind == "place" else r.piece,
            status=r.status,
            reason=r.reason,
        )
        for r in rows
    ]


@debug_router.get("/settings/{pack}/art")
async def pack_art(request: Request, _p: DebugDep, pack: PackId) -> list[ArtPieceOut]:
    """How far a pack's art is painted. Never its words, names or pictures: a pack's places
    are the GM's, and the owner plays these adventures (RPG_PACK_ART_PLAN.md §1)."""
    request.state.debug_detail = f"rpg pack art {pack}"
    return _progress(await _painter(request).art_progress(_DEBUG_OWNER, pack))


@debug_router.post("/settings/{pack}/art/paint", status_code=202)
async def paint_pack_art(request: Request, _p: DebugDep, pack: PackId) -> list[ArtPieceOut]:
    """Sync a pack's art with its file and paint what waits, failed pieces again included."""
    request.state.debug_detail = f"rpg pack art paint {pack}"
    painter, library = _painter(request), _library(request)
    if library is None:
        raise HTTPException(503, "The game isn't available on this box.")
    if not painter.available():
        raise HTTPException(503, "The image model isn't on this box; nothing can paint.")
    try:
        setting = await library.get(_DEBUG_OWNER, pack)
    except NotFoundError:
        raise HTTPException(404, "There is no such setting.") from None
    await painter.load_art(_DEBUG_OWNER, setting, force=True)
    return _progress(await painter.art_progress(_DEBUG_OWNER, pack))
