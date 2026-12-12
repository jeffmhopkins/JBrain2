"""Traveller's private data: the rules packs and the book corpus (`docs/plans/TRAVELLER_PLAN.md`
§2, T0).

- `router` — the owner (`OwnerDep`), under `/api/rpg`: the rules packs on the box, a pack's
  glossary (the info boxes' text) and skill list, and the books with a search over the ones a
  player may read.
- `debug_router` — a debug token, under `/api/debug/rpg`: the same reads, plus loading and
  removing a rules pack (`POST /rules` `{text}`) and a book (`POST /books`), since the packs
  and books are the owner's own copies of what he bought and reach the box only from his
  private sources (owner rule 10: no operator feature is shell-only).

A campaign book's text is the referee's alone (the owner is a player): no route here returns a
line of a `gm` book, only its title and size, and search reads `rules` books only.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, TypeVar, cast

from fastapi import APIRouter, HTTPException, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field, ValidationError

from jbrain.api.deps import DebugDep, OwnerDep
from jbrain.db.session import SessionContext
from jbrain.rpg.traveller import inventory
from jbrain.rpg.traveller.books import (
    QUERY_MAX,
    SECTION_NAME_MAX,
    SECTION_TEXT_MAX,
    SECTIONS_MAX,
    TITLE_MAX,
    BookError,
    SqlBooks,
    make_book,
)
from jbrain.rpg.traveller.pack import (
    GLOSSARY_KINDS,
    MAX_PACK_CHARS,
    LibraryFullError,
    RulesLibrary,
    RulesPack,
    RulesPackError,
    pack_view,
)

router = APIRouter(prefix="/rpg", tags=["rpg"])
debug_router = APIRouter(prefix="/debug/rpg")

_DEBUG_OWNER = SessionContext(principal_id="debug-console", principal_kind="owner")
_ID = r"^[a-z][a-z0-9_]{1,39}$"
PackId = Annotated[str, Path(min_length=2, max_length=40, pattern=_ID)]
BookId = Annotated[str, Path(min_length=2, max_length=40, pattern=_ID)]
GLOSSARY_LIMIT = 2000
# A body is read counted, before any JSON is decoded: the models' per-field limits alone would
# let thousands of maximal sections, hundreds of megabytes, be decoded before a total is checked.
RULES_BODY_MAX = 12 * 1024 * 1024
BOOK_BODY_MAX = 16 * 1024 * 1024


class RulesIn(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_PACK_CHARS)


class SectionIn(BaseModel):
    section: str = Field(min_length=1, max_length=SECTION_NAME_MAX)
    pages: str | int
    text: str = Field(min_length=1, max_length=SECTION_TEXT_MAX)


class BookIn(BaseModel):
    book: str = Field(min_length=2, max_length=40, pattern=_ID)
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    visibility: Literal["rules", "gm"]
    sections: list[SectionIn] = Field(min_length=1, max_length=SECTIONS_MAX)


_M = TypeVar("_M", bound=BaseModel)


async def _bounded(request: Request, model: type[_M], cap: int) -> _M:
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > cap:
        raise HTTPException(413, f"An upload is at most {cap // (1024 * 1024)} MiB.")
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > cap:
            raise HTTPException(413, f"An upload is at most {cap // (1024 * 1024)} MiB.")
        chunks.append(chunk)
    try:
        return model.model_validate_json(b"".join(chunks))
    except ValidationError as exc:
        # The shape FastAPI's own body errors take, so a client reads one kind of 422.
        raise RequestValidationError(
            [{**e, "loc": ("body", *e["loc"])} for e in exc.errors(include_url=False)]
        ) from None


def _library(request: Request) -> RulesLibrary:
    found = getattr(request.app.state, "rpg_rules", None)
    if found is None:
        raise HTTPException(503, "The RPG isn't available on this box.")
    return cast(RulesLibrary, found)


def _books(request: Request) -> SqlBooks:
    found = getattr(request.app.state, "rpg_books", None)
    if found is None:
        raise HTTPException(503, "The RPG isn't available on this box.")
    return cast(SqlBooks, found)


def _owner(owner: Any) -> SessionContext:
    return SessionContext(principal_id=owner.id, principal_kind="owner")


async def _pack(request: Request, ctx: SessionContext, pack_id: str) -> RulesPack:
    pack = await _library(request).get(ctx, pack_id)
    if pack is None:
        raise HTTPException(404, f"There is no rules pack {pack_id!r} on this box.")
    return pack


# ---------- handlers, shared by the owner and the debug routes ----------


async def _packs(request: Request, ctx: SessionContext) -> list[dict[str, Any]]:
    return [pack_view(p) for p in (await _library(request).all(ctx)).values()]


async def _glossary(
    request: Request, ctx: SessionContext, pack_id: str, q: str, kind: str | None
) -> list[dict[str, Any]]:
    pack = await _pack(request, ctx, pack_id)
    entries = pack.find_terms(q, GLOSSARY_LIMIT) if q.strip() else list(pack.glossary)
    return [e.to_dict() for e in entries if kind is None or e.kind == kind][:GLOSSARY_LIMIT]


async def _term(request: Request, ctx: SessionContext, pack_id: str, name: str) -> dict[str, Any]:
    entry = (await _pack(request, ctx, pack_id)).term(name)
    if entry is None:
        raise HTTPException(404, f"The glossary has no {name!r}.")
    return entry.to_dict()


async def _skills(request: Request, ctx: SessionContext, pack_id: str) -> list[dict[str, Any]]:
    return [s.to_dict() for s in (await _pack(request, ctx, pack_id)).skills]


async def _list_books(request: Request, ctx: SessionContext) -> list[dict[str, Any]]:
    return [b.to_dict() for b in await _books(request).books(ctx)]


async def _search(
    request: Request, ctx: SessionContext, q: str, book: str | None, limit: int
) -> list[dict[str, Any]]:
    hits = await _books(request).search(
        ctx, q, books=None if book is None else (book,), limit=limit
    )
    return [h.to_dict() for h in hits]


async def _add_rules(request: Request, ctx: SessionContext, body: RulesIn) -> dict[str, Any]:
    try:
        return pack_view(await _library(request).add(ctx, body.text))
    except LibraryFullError as exc:
        raise HTTPException(409, str(exc)) from None
    except RulesPackError as exc:
        raise HTTPException(422, str(exc)) from None


async def _remove_rules(request: Request, ctx: SessionContext, pack_id: str) -> None:
    if not await _library(request).remove(ctx, pack_id):
        raise HTTPException(404, f"There is no rules pack {pack_id!r} on this box.")


async def _add_book(request: Request, ctx: SessionContext, body: BookIn) -> dict[str, Any]:
    try:
        book = make_book(body.model_dump())
        return (await _books(request).put(ctx, book)).to_dict()
    except BookError as exc:
        raise HTTPException(422, str(exc)) from None


async def _remove_book(request: Request, ctx: SessionContext, book_id: str) -> None:
    if not await _books(request).delete(ctx, book_id):
        raise HTTPException(404, f"There is no book {book_id!r} on this box.")


SearchText = Annotated[str, Query(max_length=QUERY_MAX)]
Kind = Annotated[str | None, Query(pattern="^(" + "|".join(GLOSSARY_KINDS) + ")$")]
Limit = Annotated[int, Query(ge=1, le=25)]
BookFilter = Annotated[str | None, Query(min_length=2, max_length=40, pattern=_ID)]


# ---------- the owner ----------


@router.get("/rules")
async def list_rules(request: Request, owner: OwnerDep) -> list[dict[str, Any]]:
    return await _packs(request, _owner(owner))


@router.get("/rules/{pack_id}/glossary")
async def glossary(
    request: Request, owner: OwnerDep, pack_id: PackId, q: SearchText = "", kind: Kind = None
) -> list[dict[str, Any]]:
    return await _glossary(request, _owner(owner), pack_id, q, kind)


@router.get("/rules/{pack_id}/glossary/{name}")
async def glossary_term(
    request: Request,
    owner: OwnerDep,
    pack_id: PackId,
    name: Annotated[str, Path(min_length=1, max_length=120)],
) -> dict[str, Any]:
    return await _term(request, _owner(owner), pack_id, name)


@router.get("/rules/{pack_id}/skills")
async def skills(request: Request, owner: OwnerDep, pack_id: PackId) -> list[dict[str, Any]]:
    return await _skills(request, _owner(owner), pack_id)


@router.get("/rules/{pack_id}/gear")
async def gear(
    request: Request,
    owner: OwnerDep,
    pack_id: PackId,
    tl: Annotated[int | None, Query(ge=0, le=inventory.TL_MAX)] = None,
) -> list[dict[str, Any]]:
    """The shop's shelves: every priced piece of the pack's weapons, armour and equipment, up
    to `tl` when a trip sets one."""
    return inventory.shelf(await _pack(request, _owner(owner), pack_id), tl)


@router.get("/rules/{pack_id}/uwp")
async def uwp_codes(
    request: Request, owner: OwnerDep, pack_id: PackId
) -> dict[str, dict[str, str]]:
    """What each UWP digit means, per field, for the world card."""
    return (await _pack(request, _owner(owner), pack_id)).uwp_codes()


@router.get("/books")
async def list_books(request: Request, owner: OwnerDep) -> list[dict[str, Any]]:
    return await _list_books(request, _owner(owner))


@router.get("/books/search")
async def search_books(
    request: Request, owner: OwnerDep, q: SearchText, book: BookFilter = None, limit: Limit = 10
) -> list[dict[str, Any]]:
    return await _search(request, _owner(owner), q, book, limit)


# ---------- a debug token ----------


@debug_router.get("/rules")
async def debug_list_rules(request: Request, _p: DebugDep) -> list[dict[str, Any]]:
    request.state.debug_detail = "rpg rules"
    return await _packs(request, _DEBUG_OWNER)


@debug_router.post("/rules", status_code=201)
async def debug_add_rules(request: Request, _p: DebugDep) -> dict[str, Any]:
    request.state.debug_detail = "rpg rules add"
    body = await _bounded(request, RulesIn, RULES_BODY_MAX)
    return await _add_rules(request, _DEBUG_OWNER, body)


@debug_router.delete("/rules/{pack_id}", status_code=204)
async def debug_remove_rules(request: Request, _p: DebugDep, pack_id: PackId) -> None:
    request.state.debug_detail = f"rpg rules remove {pack_id}"
    await _remove_rules(request, _DEBUG_OWNER, pack_id)


@debug_router.get("/rules/{pack_id}/glossary")
async def debug_glossary(
    request: Request, _p: DebugDep, pack_id: PackId, q: SearchText = "", kind: Kind = None
) -> list[dict[str, Any]]:
    request.state.debug_detail = f"rpg rules {pack_id} glossary"
    return await _glossary(request, _DEBUG_OWNER, pack_id, q, kind)


@debug_router.get("/rules/{pack_id}/glossary/{name}")
async def debug_glossary_term(
    request: Request,
    _p: DebugDep,
    pack_id: PackId,
    name: Annotated[str, Path(min_length=1, max_length=120)],
) -> dict[str, Any]:
    request.state.debug_detail = f"rpg rules {pack_id} term"
    return await _term(request, _DEBUG_OWNER, pack_id, name)


@debug_router.get("/rules/{pack_id}/skills")
async def debug_skills(request: Request, _p: DebugDep, pack_id: PackId) -> list[dict[str, Any]]:
    request.state.debug_detail = f"rpg rules {pack_id} skills"
    return await _skills(request, _DEBUG_OWNER, pack_id)


@debug_router.get("/rules/{pack_id}/gear")
async def debug_gear(
    request: Request,
    _p: DebugDep,
    pack_id: PackId,
    tl: Annotated[int | None, Query(ge=0, le=inventory.TL_MAX)] = None,
) -> list[dict[str, Any]]:
    request.state.debug_detail = f"rpg rules {pack_id} gear"
    return inventory.shelf(await _pack(request, _DEBUG_OWNER, pack_id), tl)


@debug_router.get("/books")
async def debug_list_books(request: Request, _p: DebugDep) -> list[dict[str, Any]]:
    request.state.debug_detail = "rpg books"
    return await _list_books(request, _DEBUG_OWNER)


@debug_router.post("/books", status_code=201)
async def debug_add_book(request: Request, _p: DebugDep) -> dict[str, Any]:
    request.state.debug_detail = "rpg book add"
    body = await _bounded(request, BookIn, BOOK_BODY_MAX)
    request.state.debug_detail = f"rpg book add {body.book}"
    return await _add_book(request, _DEBUG_OWNER, body)


@debug_router.delete("/books/{book_id}", status_code=204)
async def debug_remove_book(request: Request, _p: DebugDep, book_id: BookId) -> None:
    request.state.debug_detail = f"rpg book remove {book_id}"
    await _remove_book(request, _DEBUG_OWNER, book_id)


@debug_router.get("/books/search")
async def debug_search_books(
    request: Request, _p: DebugDep, q: SearchText, book: BookFilter = None, limit: Limit = 10
) -> list[dict[str, Any]]:
    request.state.debug_detail = "rpg books search"
    return await _search(request, _DEBUG_OWNER, q, book, limit)
