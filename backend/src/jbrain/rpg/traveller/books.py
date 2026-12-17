"""The book corpus: the owner's books split into page-tagged, searchable sections (plan §2, T0).

Migration 0286's `app.rpg_books` and `app.rpg_book_sections`, owner-only with FORCE row-level
security. The text is the owner's own copy of books he bought, uploaded through the debug API
and never committed here.

Each book has a visibility. A `rules` book (the core rulebook) may answer the owner's and the
players' rules questions; a `gm` book (a campaign) is the referee's alone, because its pages are
the adventure and the owner is a player. So every read here takes the visibilities it may see
and defaults to `rules` only: a caller reaches a campaign's pages only by asking for `gm` by
name, and no owner or guest route does.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session

VISIBILITIES: Final = ("rules", "gm")
PLAYER_VISIBLE: Final = ("rules",)
BOOKS_MAX: Final = 20
SECTIONS_MAX: Final = 5000
SECTION_NAME_MAX: Final = 300
SECTION_TEXT_MAX: Final = 100_000
BOOK_TEXT_MAX: Final = 6_000_000
TITLE_MAX: Final = 200
QUERY_MAX: Final = 200
HITS_MAX: Final = 25
_BOOK_ID = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
_PAGES = re.compile(r"^\d{1,4}(?:-\d{1,4})?(?:, ?\d{1,4}(?:-\d{1,4})?)*$")


class BookError(ValueError):
    """A book upload the corpus refuses."""


@dataclass(frozen=True)
class Section:
    section: str
    pages: str
    text: str


@dataclass(frozen=True)
class Book:
    id: str
    title: str
    visibility: str
    sections: tuple[Section, ...]


@dataclass(frozen=True)
class BookRow:
    id: str
    title: str
    visibility: str
    sections: int
    chars: int
    updated_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "visibility": self.visibility,
            "sections": self.sections,
            "chars": self.chars,
            "updated_at": self.updated_at.isoformat(),
        }


@dataclass(frozen=True)
class Hit:
    book: str
    section: str
    pages: str
    snippet: str
    rank: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "book": self.book,
            "section": self.section,
            "pages": self.pages,
            "snippet": self.snippet,
        }


def _clean(value: str) -> str:
    # Postgres text takes no NUL, and a lone surrogate from a bad PDF extraction fails to encode.
    return value.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")


def make_book(raw: dict[str, Any]) -> Book:
    """A book from its upload, `{book, title, visibility, sections: [{section, pages, text}]}`,
    with every limit checked before any row is written."""
    book_id = raw.get("book")
    if not isinstance(book_id, str) or not _BOOK_ID.match(book_id):
        raise BookError("A book's id is 2 to 40 lower-case letters, digits or underscores.")
    title = raw.get("title")
    if not isinstance(title, str) or not title.strip() or len(title) > TITLE_MAX:
        raise BookError(f"A book needs a title of at most {TITLE_MAX} characters.")
    visibility = raw.get("visibility")
    if visibility not in VISIBILITIES:
        raise BookError(f"A book's visibility is one of {', '.join(VISIBILITIES)}.")
    sections_raw = raw.get("sections")
    if not isinstance(sections_raw, list) or not sections_raw:
        raise BookError("A book needs its sections.")
    if len(sections_raw) > SECTIONS_MAX:
        raise BookError(f"A book holds at most {SECTIONS_MAX} sections.")
    sections: list[Section] = []
    seen: set[str] = set()
    total = 0
    for i, s in enumerate(sections_raw):
        where = f"Section {i + 1}"
        if not isinstance(s, dict):
            raise BookError(f"{where} is not a mapping.")
        name, pages, body = s.get("section"), s.get("pages"), s.get("text")
        if not isinstance(name, str) or not name.strip() or len(name) > SECTION_NAME_MAX:
            raise BookError(f"{where} needs a name of at most {SECTION_NAME_MAX} characters.")
        name = _clean(" ".join(name.split()))
        if name.casefold() in seen:
            # The referee reads a section by its name (plan §5), so a name must find one.
            raise BookError(f"{where}: the name {name!r} is used twice.")
        seen.add(name.casefold())
        if isinstance(pages, int) and not isinstance(pages, bool):
            pages = str(pages)
        if not isinstance(pages, str) or not _PAGES.match(pages.strip()):
            raise BookError(f'{where} ({name}): `pages` is like "56" or "56-57".')
        if not isinstance(body, str) or not body.strip() or len(body) > SECTION_TEXT_MAX:
            raise BookError(f"{where} ({name}) needs text of at most {SECTION_TEXT_MAX} chars.")
        total += len(body)
        if total > BOOK_TEXT_MAX:
            raise BookError(f"A book holds at most {BOOK_TEXT_MAX} characters; split it in two.")
        sections.append(Section(name, pages.strip(), _clean(body.strip())))
    return Book(book_id, _clean(" ".join(title.split())), visibility, tuple(sections))


def _visible(visibility: tuple[str, ...]) -> list[str]:
    bad = [v for v in visibility if v not in VISIBILITIES]
    if bad or not visibility:
        raise BookError(f"A visibility is one of {', '.join(VISIBILITIES)}.")
    return list(visibility)


class SqlBooks:
    def __init__(self, maker: async_sessionmaker[AsyncSession]) -> None:
        self._maker = maker

    async def put(self, ctx: SessionContext, book: Book) -> BookRow:
        """Store a book whole, replacing any book of its id in one transaction."""
        async with scoped_session(self._maker, ctx) as session:
            count = await session.execute(
                text("SELECT count(*) FROM app.rpg_books WHERE id <> :id"), {"id": book.id}
            )
            if int(count.scalar_one()) >= BOOKS_MAX:
                raise BookError(f"The box holds at most {BOOKS_MAX} books.")
            await session.execute(
                text(
                    "INSERT INTO app.rpg_books (id, title, visibility) VALUES (:id, :t, :v)"
                    " ON CONFLICT (id) DO UPDATE SET title = excluded.title,"
                    " visibility = excluded.visibility, updated_at = now()"
                ),
                {"id": book.id, "t": book.title, "v": book.visibility},
            )
            await session.execute(
                text("DELETE FROM app.rpg_book_sections WHERE book = :id"), {"id": book.id}
            )
            await session.execute(
                text(
                    "INSERT INTO app.rpg_book_sections (book, ord, section, pages, body)"
                    " VALUES (:book, :ord, :section, :pages, :body)"
                ),
                [
                    {
                        "book": book.id,
                        "ord": i,
                        "section": s.section,
                        "pages": s.pages,
                        "body": s.text,
                    }
                    for i, s in enumerate(book.sections)
                ],
            )
        found = await self.book(ctx, book.id)
        if found is None:
            raise BookError("The book was not kept.")
        return found

    async def books(self, ctx: SessionContext) -> list[BookRow]:
        return await self._books(ctx, None)

    async def book(self, ctx: SessionContext, book_id: str) -> BookRow | None:
        found = await self._books(ctx, book_id)
        return found[0] if found else None

    async def _books(self, ctx: SessionContext, book_id: str | None) -> list[BookRow]:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "SELECT b.id, b.title, b.visibility, b.updated_at,"
                    " count(s.ord) AS sections, COALESCE(sum(length(s.body)), 0) AS chars"
                    " FROM app.rpg_books b LEFT JOIN app.rpg_book_sections s ON s.book = b.id"
                    " WHERE CAST(:id AS text) IS NULL OR b.id = :id"
                    " GROUP BY b.id ORDER BY b.id"
                ),
                {"id": book_id},
            )
            return [
                BookRow(
                    r["id"],
                    r["title"],
                    r["visibility"],
                    int(r["sections"]),
                    int(r["chars"]),
                    r["updated_at"],
                )
                for r in got.mappings()
            ]

    async def delete(self, ctx: SessionContext, book_id: str) -> bool:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text("DELETE FROM app.rpg_books WHERE id = :id"), {"id": book_id}
            )
            return bool(getattr(got, "rowcount", 0))

    async def search(
        self,
        ctx: SessionContext,
        query: str,
        *,
        visibility: tuple[str, ...] = PLAYER_VISIBLE,
        books: tuple[str, ...] | None = None,
        limit: int = 10,
        any_words: bool = False,
    ) -> list[Hit]:
        """Sections matching a web-style query (`"jump drive" -fuel`), best first, each with a
        snippet. Only books of the visibilities given are searched. `any_words` matches a
        section holding any of the words rather than all of them, for the retry after a long
        query found nothing: a model writes "careers list Navy Scout Merchant term" and no
        one section holds all six, though the careers chapter is there. A query that negates a word
        is left as it is: "drive -jump" widened would match nearly every section."""
        query = " ".join(query.split())[:QUERY_MAX]
        if not query:
            return []
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "WITH w AS (SELECT websearch_to_tsquery('english', :q) AS q),"
                    " q AS (SELECT CASE WHEN :any AND position('!' in w.q::text) = 0"
                    " THEN replace(w.q::text, ' & ', ' | ')::tsquery"
                    " ELSE w.q END AS q FROM w)"
                    " SELECT s.book, s.section, s.pages, ts_rank(s.tsv, q.q) AS rank,"
                    " ts_headline('english', s.body, q.q, 'MaxFragments=2, MaxWords=30,"
                    " MinWords=8, StartSel=**, StopSel=**') AS snippet"
                    " FROM app.rpg_book_sections s JOIN app.rpg_books b ON b.id = s.book, q"
                    " WHERE s.tsv @@ q.q AND b.visibility = ANY(:vis)"
                    " AND (CAST(:books AS text[]) IS NULL OR s.book = ANY(:books))"
                    " ORDER BY rank DESC, s.book, s.ord LIMIT :limit"
                ),
                {
                    "q": query,
                    "any": any_words,
                    "vis": _visible(visibility),
                    "books": None if books is None else list(books),
                    "limit": max(1, min(limit, HITS_MAX)),
                },
            )
            return [
                Hit(r["book"], r["section"], r["pages"], r["snippet"], float(r["rank"]))
                for r in got.mappings()
            ]

    async def sections(
        self, ctx: SessionContext, book_id: str, *, visibility: tuple[str, ...] = PLAYER_VISIBLE
    ) -> list[tuple[str, str]]:
        """A book's section names and pages, in book order."""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "SELECT s.section, s.pages FROM app.rpg_book_sections s"
                    " JOIN app.rpg_books b ON b.id = s.book"
                    " WHERE s.book = :id AND b.visibility = ANY(:vis) ORDER BY s.ord"
                ),
                {"id": book_id, "vis": _visible(visibility)},
            )
            return [(r["section"], r["pages"]) for r in got.mappings()]

    async def section(
        self,
        ctx: SessionContext,
        book_id: str,
        name: str,
        *,
        visibility: tuple[str, ...] = PLAYER_VISIBLE,
    ) -> Section | None:
        """One section by its name, in any case."""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "SELECT s.section, s.pages, s.body FROM app.rpg_book_sections s"
                    " JOIN app.rpg_books b ON b.id = s.book"
                    " WHERE s.book = :id AND lower(s.section) = lower(:name)"
                    " AND b.visibility = ANY(:vis)"
                ),
                {"id": book_id, "name": " ".join(name.split()), "vis": _visible(visibility)},
            )
            r = got.mappings().first()
            return None if r is None else Section(r["section"], r["pages"], r["body"])

    async def whole(
        self,
        ctx: SessionContext,
        *,
        visibility: tuple[str, ...] = PLAYER_VISIBLE,
        bodies: bool = True,
    ) -> list[Book]:
        """Every book of the visibilities given, whole and in book order: what the Traveller
        rules persona holds in its context when the turn's model has room for it. Without
        `bodies`, the sections come back empty: the contents, for a window the book overflows."""
        body = "s.body" if bodies else "'' AS body"
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    f"SELECT b.id, b.title, b.visibility, s.section, s.pages, {body}"
                    " FROM app.rpg_books b JOIN app.rpg_book_sections s ON s.book = b.id"
                    " WHERE b.visibility = ANY(:vis) ORDER BY b.id, s.ord"
                ),
                {"vis": _visible(visibility)},
            )
            books: dict[str, tuple[str, str, list[Section]]] = {}
            for r in got.mappings():
                found = books.setdefault(r["id"], (r["title"], r["visibility"], []))
                found[2].append(Section(r["section"], r["pages"], r["body"]))
        return [Book(i, t, v, tuple(s)) for i, (t, v, s) in books.items()]
