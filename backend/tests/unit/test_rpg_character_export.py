"""A character's export and import: the JSON backup and Markdown sheet come back for the owner
and a debug token, a part-made Traveller's hidden dice never leave the box, an import makes a
new character rebuilt by the code that made the original, and a file that doesn't rebuild is
refused with nothing saved. Invented rules only."""

from __future__ import annotations

import asyncio
import base64
import copy
import io
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from jbrain.api import rpg_characters
from jbrain.rpg import export
from jbrain.rpg.intake import check_build
from jbrain.rpg.store import CharacterRow
from jbrain.storage import FsBlobStore
from tests.unit.test_rpg_characters_api import REACH
from tests.unit.test_rpg_traveller_creation_api import Rpg
from tests.unit.test_rpg_traveller_creation_api import _app as traveller_app
from tests.unit.test_traveller_creation import ORDER

BASES = ["/api/rpg", "/api/debug/rpg"]
TRAVELLER = "/api/rpg/traveller/characters"
_AT = datetime(2026, 12, 10, tzinfo=UTC)


class _Rpg(Rpg):
    """The creation tests' roster, which also takes a portrait key as the real store does."""

    async def save_character(  # type: ignore[override]
        self, ctx: Any, number: int, *, portrait_key: str | None = None, **kw: Any
    ) -> bool:
        if portrait_key is not None:
            row = self.rows[number]
            self.rows[number] = CharacterRow(
                number, row.name, row.sheet, row.story, portrait_key, row.updated_at, row.ruleset
            )
            return True
        return await super().save_character(ctx, number, **kw)


def _app(tmp_path: Path) -> tuple[TestClient, Rpg, FsBlobStore]:
    client, _ = traveller_app()
    store = _Rpg()
    client.app.state.rpg = store  # type: ignore[attr-defined]
    client.app.include_router(rpg_characters.debug_router, prefix="/api")  # type: ignore[attr-defined]
    blobs = FsBlobStore(tmp_path).namespace("rpg-portraits")
    client.app.state.rpg_portraits = blobs  # type: ignore[attr-defined]
    return client, store, blobs


def _webp() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (40, 40), (200, 10, 10)).save(out, format="PNG")
    return out.getvalue()


def asyncio_put(blobs: FsBlobStore, data: bytes) -> str:
    return asyncio.run(blobs.put(data))


def asyncio_get(blobs: FsBlobStore, key: str) -> bytes:
    return asyncio.run(blobs.get(key))


def _traveller(client: TestClient, *, finish_roll: bool = True) -> int:
    number = client.post(TRAVELLER, json={"name": "Ash", "pack": "invented_rules"}).json()["id"]
    step = f"{TRAVELLER}/{number}/step"
    client.post(step, json={"action": "roll_characteristics", "dice": "engine"})
    if finish_roll:
        client.post(step, json={"action": "assign", "args": {"order": ORDER}})
    client.post(step, json={"action": "term_note", "args": {"term": 1, "text": "Grew up hard."}})
    return number


def _fitd(store: Rpg, number: int = 50) -> None:
    sheet, story = check_build(
        REACH,
        {
            "name": "Rook",
            "playbook": "Pilot",
            "actions": {"fly": 2, "scan": 2, "sneak": 2, "charm": 1},
            "ability": "Steady hands",
            "drive": "Pay the debt",
        },
    )
    store.rows[number] = CharacterRow(number, "Rook", sheet, story, None, _AT, "fitd")


@pytest.mark.parametrize("base", BASES)
def test_a_traveller_exports_without_its_hidden_dice_and_imports_as_new(
    tmp_path: Path, base: str
) -> None:
    client, store, blobs = _app(tmp_path)
    number = _traveller(client)
    row = store.rows[number]
    key = asyncio_put(blobs, _webp())
    store.rows[number] = CharacterRow(
        number,
        row.name,
        {**row.sheet, "awake": True, "first_aid": True},
        {"look": "Scar over one eye."},
        key,
        row.updated_at,
        "traveller",
    )

    got = client.get(f"{base}/characters/{number}/export")
    assert got.status_code == 200, got.text
    assert got.headers["content-disposition"] == 'attachment; filename="ash-traveller.json"'
    body = got.json()
    assert body["format"] == export.FORMAT and body["version"] == export.VERSION
    assert "boards" not in got.text
    assert base64.b64decode(body["character"]["portrait_webp"]) == asyncio_get(blobs, key)

    made = client.post(f"{base}/characters/import", json=body)
    assert made.status_code == 201, made.text
    new = made.json()
    assert new["id"] != number and new["ruleset"] == "traveller"
    assert new["story"] == {"look": "Scar over one eye."}
    assert new["portrait_url"] is not None
    kept = store.rows[new["id"]].sheet
    assert kept["roll"] is None and kept["lifepath"]["notes"] == {"1": "Grew up hard."}
    assert kept["awake"] is True and kept["first_aid"] is True
    assert kept["lifepath"]["chars"] == row.sheet["lifepath"]["chars"]


@pytest.mark.parametrize("base", BASES)
def test_the_markdown_sheet_reads_as_a_sheet(tmp_path: Path, base: str) -> None:
    client, store, _ = _app(tmp_path)
    number = _traveller(client)
    row = store.rows[number]
    store.rows[number] = CharacterRow(
        number,
        row.name,
        {**row.sheet, "marks": "A burn on the left hand."},
        {"history": "Born on Quorra's moon.", "look": "Tall, grey coat."},
        None,
        row.updated_at,
        "traveller",
    )
    got = client.get(f"{base}/characters/{number}/export.md")
    assert got.status_code == 200
    assert got.headers["content-type"].startswith("text/markdown")
    text = got.text
    assert text.startswith("# Ash\n")
    for part in (
        "## Characteristics",
        "| STR | DEX | END | INT | EDU | SOC |",
        "## Skills",
        "## Current appearance\n\nTall, grey coat.",
        "## History\n\nBorn on Quorra's moon.",
        "## Marked in play",
        "> Grew up hard.",
    ):
        assert part in text, part


def test_a_dice_pool_character_round_trips(tmp_path: Path) -> None:
    client, store, _ = _app(tmp_path)
    _fitd(store)
    body = client.get("/api/rpg/characters/50/export").json()
    assert body["character"]["sheet"]["playbook"] == "Pilot"
    assert body["character"]["portrait_webp"] is None
    md = client.get("/api/rpg/characters/50/export.md").text
    assert "**Playbook:** Pilot" in md and "## Drive\n\nPay the debt" in md
    made = client.post("/api/rpg/characters/import", json=body)
    assert made.status_code == 201, made.text
    assert made.json()["sheet"]["actions"]["fly"] == 2
    assert made.json()["setting"] == "kestrel_reach"


@pytest.mark.parametrize(
    ("change", "says"),
    [
        (lambda b: b.update(format="something.else"), "isn't a character"),
        (lambda b: b.update(version=99), "version"),
        (lambda b: b["character"].update(ruleset="dnd"), "plays by one of"),
        (lambda b: b["character"].update(sheet="nope"), "sheet is missing"),
        (lambda b: b["character"]["sheet"].update(pack="missing_pack"), "isn't on this box"),
        (lambda b: b["character"]["sheet"].pop("lifepath"), "no lifepath"),
        (lambda b: b["character"]["sheet"]["lifepath"].update(step="flying"), "doesn't fit"),
        (
            lambda b: b["character"]["sheet"]["lifepath"]["chars"]["full"].update(STR=99),
            "doesn't fit",
        ),
        (lambda b: b["character"]["sheet"]["lifepath"].update(pending=[{}]), "no kind"),
        (lambda b: b["character"]["sheet"]["lifepath"].update(current=7), "current career"),
        (lambda b: b["character"]["sheet"]["lifepath"].update(skills=[1]), "skills"),
        (
            lambda b: b["character"]["sheet"]["lifepath"]["skills"].update(specialities=[]),
            "skills",
        ),
        (lambda b: b["character"]["sheet"]["lifepath"].update(notes={"²": "x"}), "note"),
        (lambda b: b["character"].update(story={"look": "x" * 5000}), "story"),
        (lambda b: b["character"].update(portrait_webp="!!notbase64"), "portrait"),
        (
            lambda b: b["character"].update(portrait_webp=base64.b64encode(b"zz").decode()),
            "portrait",
        ),
    ],
)
def test_a_file_that_does_not_rebuild_is_refused(tmp_path: Path, change: Any, says: str) -> None:
    client, store, _ = _app(tmp_path)
    number = _traveller(client)
    body = client.get(f"/api/rpg/characters/{number}/export").json()
    bad = copy.deepcopy(body)
    change(bad)
    before = len(store.rows)
    got = client.post("/api/rpg/characters/import", json=bad)
    assert got.status_code in (409, 422), got.text
    assert says in got.json()["detail"]
    assert len(store.rows) == before


def test_a_dice_pool_sheet_past_the_rules_is_refused(tmp_path: Path) -> None:
    client, store, _ = _app(tmp_path)
    _fitd(store)
    body = client.get("/api/rpg/characters/50/export").json()
    for change in ({"actions": {"fly": 9}}, {"stress": 40}, {"actions": {"swim": 1}}):
        bad = copy.deepcopy(body)
        bad["character"]["sheet"].update(change)
        assert client.post("/api/rpg/characters/import", json=bad).status_code == 422


def test_an_import_that_is_not_json_or_too_big_is_refused(tmp_path: Path) -> None:
    client, _, _ = _app(tmp_path)
    url = "/api/rpg/characters/import"
    assert client.post(url, content=b"{not json").status_code == 422
    huge = b" " * (export.IMPORT_MAX_BYTES + 1)
    assert client.post(url, content=huge).status_code == 413


def test_a_missing_character_is_a_404(tmp_path: Path) -> None:
    client, _, _ = _app(tmp_path)
    assert client.get("/api/rpg/characters/9/export").status_code == 404
    assert client.get("/api/rpg/characters/9/export.md").status_code == 404


def test_a_traveller_mid_roll_exports_without_its_dice_and_wont_import(tmp_path: Path) -> None:
    """Dealt dice are the owner's next faces: the backup never carries them, and a backup
    taken then is refused rather than imported with a fresh roll the owner could keep redoing."""
    client, store, _ = _app(tmp_path)
    number = client.post(TRAVELLER, json={"name": "Bo", "pack": "invented_rules"}).json()["id"]
    dealt = client.post(
        f"{TRAVELLER}/{number}/step", json={"action": "roll_characteristics", "dice": "mine"}
    )
    assert dealt.status_code == 200, dealt.text
    assert isinstance(store.rows[number].sheet.get("roll"), dict)
    got = client.get(f"/api/rpg/characters/{number}/export")
    assert got.status_code == 200
    assert "boards" not in got.text
    before = len(store.rows)
    refused = client.post("/api/rpg/characters/import", json=got.json())
    assert refused.status_code == 422
    assert "dice were dealt" in refused.json()["detail"]
    assert len(store.rows) == before
    # Its sheet still renders, characteristics not yet rolled.
    md = client.get(f"/api/rpg/characters/{number}/export.md")
    assert md.status_code == 200 and md.text.startswith("# Bo\n")


def test_deep_json_and_an_unknown_setting_are_refused(tmp_path: Path) -> None:
    client, store, _ = _app(tmp_path)
    url = "/api/rpg/characters/import"
    assert client.post(url, content=b"[" * 100_000 + b"]" * 100_000).status_code == 422
    assert client.post(url, content=b'{"stress": Infinity}').status_code == 422
    _fitd(store)
    body = client.get("/api/rpg/characters/50/export").json()
    body["character"]["sheet"]["setting"] = "nowhere"
    got = client.post(url, json=body)
    assert got.status_code == 422 and "no setting" in got.json()["detail"]


def test_an_odd_sheet_still_renders() -> None:
    row = CharacterRow(1, "Odd", {"lifepath": {"step": "term"}}, {}, None, _AT, "traveller")
    text = export.markdown(row, now=_AT)
    assert "Still being made" in text and "- none" in text
    broken = CharacterRow(2, "Broken", {"playbook": "Pilot"}, {}, None, _AT, "fitd")
    assert "can't be read" in export.markdown(broken, now=_AT)
    assert export.filename(broken, "md") == "broken-fitd.md"
    assert export.filename(CharacterRow(3, "Ünï", {}, {}, None, _AT), "json") == "n-fitd.json"
