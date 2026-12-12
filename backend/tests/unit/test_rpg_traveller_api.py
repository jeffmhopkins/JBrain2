"""Traveller's pack and book routes: the owner reads, a debug token also loads and removes, every
refusal maps to its status, and no route serves a line of a GM-only book. Invented data only."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from jbrain.api import rpg_traveller
from jbrain.api.deps import current_debug_principal, owner_only
from jbrain.auth.service import PrincipalInfo
from jbrain.rpg.traveller import books as bk
from jbrain.rpg.traveller import pack as p
from tests.unit.test_rpg_campaign import Blobs, Kv
from tests.unit.test_rpg_traveller_pack import text

OWNER = PrincipalInfo(id="o1", kind="owner", label="owner")
DEBUG = PrincipalInfo(id="cap1", kind="capability_token", label="token")
BASES = ["/api/rpg", "/api/debug/rpg"]
_AT = datetime(2026, 12, 9, tzinfo=UTC)


class FakeBooks:
    """The corpus in memory, holding to `SqlBooks`'s visibility rule."""

    def __init__(self) -> None:
        self.held: dict[str, bk.Book] = {}
        self.searched: list[tuple[str, ...]] = []

    def _row(self, b: bk.Book) -> bk.BookRow:
        chars = sum(len(s.text) for s in b.sections)
        return bk.BookRow(b.id, b.title, b.visibility, len(b.sections), chars, _AT)

    async def put(self, ctx: Any, book: bk.Book) -> bk.BookRow:
        if book.id not in self.held and len(self.held) >= bk.BOOKS_MAX:
            raise bk.BookError("full")
        self.held[book.id] = book
        return self._row(book)

    async def books(self, ctx: Any) -> list[bk.BookRow]:
        return [self._row(b) for b in self.held.values()]

    async def delete(self, ctx: Any, book_id: str) -> bool:
        return self.held.pop(book_id, None) is not None

    async def search(
        self,
        ctx: Any,
        query: str,
        *,
        visibility: tuple[str, ...] = bk.PLAYER_VISIBLE,
        books: tuple[str, ...] | None = None,
        limit: int = 10,
    ) -> list[bk.Hit]:
        self.searched.append(visibility)
        return [
            bk.Hit(b.id, s.section, s.pages, s.text[:40], 1.0)
            for b in self.held.values()
            if b.visibility in visibility and (books is None or b.id in books)
            for s in b.sections
            if query.casefold() in s.text.casefold()
        ][:limit]


def _refuse() -> None:
    raise HTTPException(401)


def _app(*, owner: bool = True, debug: bool = True, wired: bool = True) -> TestClient:
    app = FastAPI()
    app.include_router(rpg_traveller.router, prefix="/api")
    app.include_router(rpg_traveller.debug_router, prefix="/api")
    app.dependency_overrides[owner_only] = (lambda: OWNER) if owner else _refuse
    app.dependency_overrides[current_debug_principal] = (lambda: DEBUG) if debug else _refuse
    if wired:
        app.state.rpg_rules = p.RulesLibrary(Blobs(), Kv())
        app.state.rpg_books = FakeBooks()
    return TestClient(app)


def book(book_id: str = "starwright", visibility: str = "rules", **extra: Any) -> dict[str, Any]:
    return {
        "book": book_id,
        "title": "The Starwright Book",
        "visibility": visibility,
        "sections": [
            {"section": "Folding", "pages": 12, "text": "A fold takes a week of folded time."},
            {"section": "Welding", "pages": "40-41", "text": "Plates join in vacuum."},
        ],
        **extra,
    }


@pytest.mark.parametrize("base", BASES)
def test_a_loaded_pack_serves_its_glossary_and_skills(base: str) -> None:
    client = _app()
    assert client.post("/api/debug/rpg/rules", json={"text": text()}).status_code == 201
    listed = client.get(f"{base}/rules").json()
    assert [r["id"] for r in listed] == ["starwright_rules"]
    assert listed[0]["counts"]["glossary"] == 2
    every = client.get(f"{base}/rules/starwright_rules/glossary").json()
    assert [e["id"] for e in every] == ["fold_drive", "fold_limit"]
    found = client.get(f"{base}/rules/starwright_rules/glossary", params={"q": "mass"}).json()
    assert [e["id"] for e in found] == ["fold_limit"]
    rules = client.get(f"{base}/rules/starwright_rules/glossary", params={"kind": "rule"}).json()
    assert [e["id"] for e in rules] == ["fold_limit"]
    term = client.get(f"{base}/rules/starwright_rules/glossary/F-drive").json()
    assert term["id"] == "fold_drive" and term["pages"] == "12-13"
    assert client.get(f"{base}/rules/starwright_rules/glossary/warp").status_code == 404
    skills = client.get(f"{base}/rules/starwright_rules/skills").json()
    assert [s["name"] for s in skills] == ["Hull Welding", "Star Reading"]
    assert client.get(f"{base}/rules/nope_pack/skills").status_code == 404
    assert client.get(f"{base}/rules/BAD/skills").status_code == 422
    assert client.get(f"{base}/rules/starwright_rules/glossary?kind=magic").status_code == 422


def test_the_world_card_reads_each_uwp_code_in_the_pack_s_words() -> None:
    client = _app()
    uwp = [
        {"id": "starport", "name": "Starport", "codes": {"b": "Good: fuel and repairs", "X": 7}},
        {"id": "size", "name": "Size", "codes": "not a mapping"},
    ]
    assert client.post("/api/debug/rpg/rules", json={"text": text(uwp=uwp)}).status_code == 201
    got = client.get("/api/rpg/rules/starwright_rules/uwp").json()
    assert got == {"starport": {"B": "Good: fuel and repairs", "X": "7"}}
    assert client.get("/api/rpg/rules/nope_pack/uwp").status_code == 404


@pytest.mark.parametrize("base", BASES)
def test_the_shop_lists_the_pack_s_priced_gear_up_to_a_tl(base: str) -> None:
    from tests.unit.test_traveller_inventory import GEAR

    client = _app()
    assert client.post("/api/debug/rpg/rules", json={"text": text(**GEAR)}).status_code == 201
    every = client.get(f"{base}/rules/starwright_rules/gear").json()
    assert [g["name"] for g in every] == ["Vacc Suit", "Arc Lance", "Dart Pistol"]
    assert every[0]["stats"]["kg"] == 8 and every[0]["pages"] == "50"
    capped = client.get(f"{base}/rules/starwright_rules/gear", params={"tl": 8}).json()
    assert [g["name"] for g in capped] == ["Vacc Suit", "Dart Pistol"]
    assert client.get(f"{base}/rules/starwright_rules/gear", params={"tl": 99}).status_code == 422
    assert client.get(f"{base}/rules/nope_pack/gear").status_code == 404


def test_only_a_debug_token_loads_or_removes_a_pack() -> None:
    client = _app(debug=False)
    assert client.post("/api/debug/rpg/rules", json={"text": text()}).status_code == 401
    assert client.post("/api/rpg/rules", json={"text": text()}).status_code == 405
    client = _app(owner=False)
    assert client.get("/api/rpg/rules").status_code == 401


def test_a_pack_is_refused_replaced_capped_and_removed() -> None:
    client = _app()
    bad = client.post("/api/debug/rpg/rules", json={"text": text(kind="setting")})
    assert bad.status_code == 422 and "`kind` must be rules" in bad.json()["detail"]
    assert client.post("/api/debug/rpg/rules", json={"text": ""}).status_code == 422
    assert client.post("/api/debug/rpg/rules", json={"text": text()}).status_code == 201
    again = client.post("/api/debug/rpg/rules", json={"text": text(name="Revised")})
    assert again.status_code == 201 and again.json()["name"] == "Revised"
    lib: p.RulesLibrary = client.app.state.rpg_rules  # type: ignore[attr-defined]
    lib._kv.held[p.PACKS_KEY].update(  # type: ignore[attr-defined]  # noqa: SLF001
        {f"p{i}": f"{i:064x}" for i in range(p.PACKS_MAX - 1)}
    )
    full = client.post("/api/debug/rpg/rules", json={"text": text(id="another_pack")})
    assert full.status_code == 409
    assert client.delete("/api/debug/rpg/rules/starwright_rules").status_code == 204
    assert client.delete("/api/debug/rpg/rules/starwright_rules").status_code == 404


@pytest.mark.parametrize("base", BASES)
def test_books_are_loaded_listed_searched_and_removed(base: str) -> None:
    client = _app()
    made = client.post("/api/debug/rpg/books", json=book())
    assert made.status_code == 201
    assert made.json()["sections"] == 2 and made.json()["visibility"] == "rules"
    assert client.post("/api/debug/rpg/books", json=book("adventure", "gm")).status_code == 201
    listed = client.get(f"{base}/books").json()
    assert {b["id"]: b["visibility"] for b in listed} == {"starwright": "rules", "adventure": "gm"}
    hits = client.get(f"{base}/books/search", params={"q": "fold"}).json()
    # The GM-only copy holds the same words and is never searched.
    assert [h["book"] for h in hits] == ["starwright"] and hits[0]["pages"] == "12"
    assert "rank" not in hits[0]
    only = client.get(f"{base}/books/search", params={"q": "fold", "book": "adventure"}).json()
    assert only == []
    books: FakeBooks = client.app.state.rpg_books  # type: ignore[attr-defined]
    assert set(books.searched) == {bk.PLAYER_VISIBLE}
    assert client.get(f"{base}/books/search").status_code == 422
    assert client.get(f"{base}/books/search", params={"q": "x", "limit": 99}).status_code == 422
    assert client.delete("/api/debug/rpg/books/adventure").status_code == 204
    assert client.delete("/api/debug/rpg/books/adventure").status_code == 404


@pytest.mark.parametrize(
    ("body", "status"),
    [
        (book(visibility="everyone"), 422),
        (book(book_id="Bad Id"), 422),
        (book(sections=[]), 422),
        (
            book(
                sections=[
                    {"section": "Folding", "pages": "1", "text": "a"},
                    {"section": "folding", "pages": "2", "text": "b"},
                ]
            ),
            422,
        ),
        (book(sections=[{"section": "A", "pages": "one", "text": "a"}]), 422),
    ],
)
def test_a_bad_book_is_refused(body: dict[str, Any], status: int) -> None:
    got = _app().post("/api/debug/rpg/books", json=body)
    assert got.status_code == status, got.text


def test_unwired_services_answer_503() -> None:
    client = _app(wired=False)
    assert client.get("/api/rpg/rules").status_code == 503
    assert client.get("/api/rpg/books").status_code == 503
    assert client.post("/api/debug/rpg/books", json=book()).status_code == 503


def test_an_upload_past_its_body_cap_is_refused_before_it_is_decoded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(rpg_traveller, "BOOK_BODY_MAX", 1000)
    monkeypatch.setattr(rpg_traveller, "RULES_BODY_MAX", 1000)
    client = _app()
    big = book(sections=[{"section": "A", "pages": "1", "text": "x" * 2000}])
    assert client.post("/api/debug/rpg/books", json=big).status_code == 413
    assert client.post("/api/debug/rpg/rules", json={"text": "x" * 2000}).status_code == 413

    def chunks() -> Any:
        yield b'{"text": "'
        yield b"x" * 2000
        yield b'"}'

    # A body with no length is counted as it arrives.
    streamed = client.post(
        "/api/debug/rpg/rules", content=chunks(), headers={"content-type": "application/json"}
    )
    assert streamed.status_code == 413
    assert client.post("/api/debug/rpg/books", content=b"{not json").status_code == 422


@pytest.mark.parametrize(
    "raw", ["a: " + "[" * 100 + "]" * 100, "a: &a [x]\nb: *a\n", "- 1\n", "a: ["]
)
def test_an_unreadable_rules_text_is_a_422_with_its_reason(raw: str) -> None:
    got = _app().post("/api/debug/rpg/rules", json={"text": raw})
    assert got.status_code == 422 and isinstance(got.json()["detail"], str)


def test_a_bad_upload_body_reads_as_fastapis_own_422() -> None:
    got = _app().post("/api/debug/rpg/books", json={**book(), "title": ""})
    assert got.status_code == 422
    assert got.json()["detail"][0]["loc"] == ["body", "title"]
