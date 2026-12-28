"""Card stacks against real Postgres: RLS isolation per CLAUDE.md rule 3 (migration 0412),
and the repo's SQL (a scan's save and rescan, the owner's answers, the cascade).

A stack is `general`: a full owner and a general-scoped session read and write it; a
health-only session, a device key and an unscoped session see nothing and write nothing,
in either table.
"""

import uuid
from pathlib import Path
from typing import Any, cast

import pytest
from sqlalchemy import CursorResult, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.auth.repo import SqlAuthRepo
from jbrain.auth.service import rotate_owner_key
from jbrain.blob_refs import free_unreferenced
from jbrain.cards.catalog import Lookup, Match, Price
from jbrain.cards.pipeline import ScannedCard
from jbrain.cards.read import CardRead
from jbrain.cards.repo import CardStackRepo
from jbrain.db.session import SessionContext, device_context, scoped_session
from jbrain.jshare.content import new_slug
from tests.conftest import docker_available
from tests.integration.test_location_rls import _device, maker  # noqa: F401
from tests.integration.test_rls import OWNER, UNSCOPED, database_url, scoped_owner  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

SOURCE = "a" * 64


def match(catalog_id: str, name: str, market: float | None, *, currency: str = "USD") -> Match:
    price = (
        Price("tcgplayer", "holofoil", currency, market, None, "2026-12-27")
        if market is not None
        else None
    )
    return Match(catalog_id, name, "6", "Base Set", 102, "Rare Holo", None, ("Water",), price)


def scanned(
    name: str,
    lookup: Lookup,
    *,
    condition: str = "NM",
    crop: bytes | None = b"jpeg",
) -> ScannedCard:
    read = CardRead(
        corners=((0, 0), (0, 1), (1, 1), (1, 0)),
        kind="pokemon",
        name=name,
        number="6/102",
        set_name=None,
        illustrator=None,
        hp=100,
        attacks=("Dragon Rage",),
        rarity=None,
        first_edition=False,
        condition=condition,
        condition_notes="",
        confidence=0.9,
        number_confidence=0.9,
    )
    return ScannedCard(read=read, timestamp_ms=1200, crop_jpeg=crop, lookup=lookup)


def _sha(n: int) -> str:
    return f"{n:064x}"


async def test_only_a_general_scope_sees_or_writes_stacks(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    repo = CardStackRepo(maker)
    stack = await repo.create(OWNER, title="Mine", source_kind="video", source_sha256s=[SOURCE])
    await repo.save_scan(
        OWNER,
        stack.id,
        [(scanned("Gyarados", Lookup(match("base1-6", "Gyarados", 50.0))), _sha(1))],
        frames=10,
        stills=1,
    )
    general = scoped_owner("general")
    seen = await repo.get(general, stack.id)
    assert seen is not None and [c.name for c in seen.cards] == ["Gyarados"]
    made = await repo.create(general, title="Theirs", source_kind="photos", source_sha256s=[SOURCE])
    assert {s.id for s in await repo.list_stacks(OWNER)} >= {stack.id, made.id}

    dev_pid, dev_sid = await _device(maker, "phone")
    others: list[SessionContext] = [
        scoped_owner("health"),
        UNSCOPED,
        device_context(dev_pid, dev_sid),
    ]
    for ctx in others:
        assert await repo.get(ctx, stack.id) is None, ctx
        assert await repo.list_stacks(ctx) == [], ctx
        with pytest.raises(DBAPIError):
            await repo.create(ctx, title="x", source_kind="video", source_sha256s=[SOURCE])
        async with scoped_session(maker, ctx) as s:
            for sql in (
                "UPDATE app.card_stacks SET title = 'x' WHERE id = cast(:id AS uuid)",
                "UPDATE app.card_stack_cards SET removed = true WHERE stack_id = cast(:id AS uuid)",
                "DELETE FROM app.card_stack_cards WHERE stack_id = cast(:id AS uuid)",
                "DELETE FROM app.card_stacks WHERE id = cast(:id AS uuid)",
            ):
                done = cast(CursorResult[Any], await s.execute(text(sql), {"id": stack.id}))
                assert done.rowcount == 0, (ctx, sql)
        with pytest.raises(DBAPIError):
            async with scoped_session(maker, ctx) as s:
                await s.execute(
                    text(
                        "INSERT INTO app.card_stack_cards (stack_id, position, kind, name,"
                        " condition, confidence, number_confidence, seen, domain_code)"
                        " VALUES (cast(:id AS uuid), 9, 'pokemon', 'x', 'NM', 1, 1, 1,"
                        " 'general')"
                    ),
                    {"id": stack.id},
                )
    still = await repo.get(OWNER, stack.id)
    assert still is not None and still.title == "Mine" and len(still.cards) == 1


async def test_a_rescan_replaces_the_cards_and_hands_back_the_old_pictures(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    repo = CardStackRepo(maker)
    stack = await repo.create(OWNER, title="t", source_kind="video", source_sha256s=[SOURCE])
    first = await repo.save_scan(
        OWNER,
        stack.id,
        [
            (scanned("Gyarados", Lookup(match("base1-6", "Gyarados", 50.0))), _sha(1)),
            (scanned("Mystery", Lookup(None, (), "no card by that name")), None),
        ],
        frames=10,
        stills=2,
    )
    assert first == []
    assert await repo.start_scan(OWNER, stack.id) is not None
    assert await repo.start_scan(OWNER, stack.id) is None, "already scanning"
    again = await repo.save_scan(
        OWNER,
        stack.id,
        [(scanned("Pikachu", Lookup(match("xy1-42", "Pikachu", 2.0))), _sha(2))],
        frames=12,
        stills=1,
    )
    assert again == [_sha(1)]
    got = await repo.get(OWNER, stack.id)
    assert got is not None and got.status == "ready" and got.frames == 12
    assert [c.name for c in got.cards] == ["Pikachu"]

    await repo.fail_scan(OWNER, stack.id, "the vision model did not answer")
    failed = await repo.get(OWNER, stack.id)
    assert failed is not None and failed.status == "failed"
    assert failed.error == "the vision model did not answer"

    await repo.delete(OWNER, stack.id)
    gone = await repo.save_scan(OWNER, stack.id, [], frames=0, stills=0)
    assert gone is None


async def test_the_owners_answers_pick_only_among_the_candidates(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    repo = CardStackRepo(maker)
    stack = await repo.create(OWNER, title="t", source_kind="photos", source_sha256s=[SOURCE])
    ask = Lookup(
        None,
        (match("a-1", "Mewtwo ex", 3.0), match("b-2", "Mewtwo ex", 9.0)),
        "more than one printing fits what was read",
    )
    euro = Lookup(match("c-3", "Eevee", 4.0, currency="EUR"))
    await repo.save_scan(
        OWNER,
        stack.id,
        [(scanned("Mewtwo ex", ask), None), (scanned("Eevee", euro, condition="LP"), None)],
        frames=0,
        stills=2,
    )
    got = await repo.get(OWNER, stack.id)
    assert got is not None and got.open_questions == 1 and got.total_value == 0.0
    mewtwo, eevee = sorted(got.cards, key=lambda c: c.position)
    assert mewtwo.question == "more than one printing fits what was read"
    assert eevee.value == 3.2 and eevee.currency == "EUR"

    with pytest.raises(ValueError, match="not one of this card's candidates"):
        await repo.update_card(OWNER, stack.id, mewtwo.id, catalog_id="zzz-9")
    picked = await repo.update_card(OWNER, stack.id, mewtwo.id, catalog_id="b-2")
    assert picked is not None and picked.match is not None
    assert picked.match.catalog_id == "b-2" and picked.question == ""
    assert [m.catalog_id for m in picked.candidates] == ["a-1"]

    fixed = await repo.update_card(OWNER, stack.id, mewtwo.id, condition="MP")
    assert fixed is not None and fixed.value == 5.4

    after = await repo.get(OWNER, stack.id)
    assert after is not None and after.open_questions == 0 and after.total_value == 5.4
    # Dollar cards first, then the euro-only one.
    assert [c.name for c in after.kept] == ["Mewtwo ex", "Eevee"]

    none = await repo.update_card(OWNER, stack.id, mewtwo.id, unmatch=True)
    assert none is not None and none.match is None
    assert none.question == "you said it is none of these"
    assert {m.catalog_id for m in none.candidates} == {"a-1", "b-2"}

    removed = await repo.update_card(OWNER, stack.id, eevee.id, removed=True)
    assert removed is not None and removed.removed
    last = await repo.get(OWNER, stack.id)
    assert last is not None and [c.name for c in last.kept] == ["Mewtwo ex"]
    assert await repo.update_card(OWNER, stack.id, str(uuid.uuid4()), removed=True) is None


async def test_deleting_a_stack_takes_its_cards(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    repo = CardStackRepo(maker)
    stack = await repo.create(OWNER, title="t", source_kind="video", source_sha256s=[SOURCE])
    await repo.save_scan(
        OWNER,
        stack.id,
        [(scanned("Gyarados", Lookup(match("base1-6", "Gyarados", 50.0))), _sha(1))],
        frames=1,
        stills=1,
    )
    assert await repo.rename(OWNER, stack.id, "Renamed")
    # Two publishes at once: only the first records its page.
    await rotate_owner_key(SqlAuthRepo(maker))
    async with scoped_session(maker, OWNER) as s:
        owner_id = str(
            (await s.execute(text("SELECT id FROM app.principals WHERE kind = 'owner'"))).scalar()
        )
        items = [
            str(
                (
                    await s.execute(
                        text(
                            "INSERT INTO app.jshare_items (principal_id, slug, title, kind,"
                            " filename, media_type, size_bytes, blob_sha256, site_root)"
                            " VALUES (cast(:pid AS uuid), :slug, 't', 'site', 'cards.zip',"
                            " 'application/zip', 1, :sha, '') RETURNING id"
                        ),
                        {"pid": owner_id, "slug": new_slug(), "sha": _sha(9)},
                    )
                ).scalar_one()
            )
            for _ in range(2)
        ]
    assert await repo.claim_share(OWNER, stack.id, items[0])
    assert not await repo.claim_share(OWNER, stack.id, items[1])
    shared = await repo.get(OWNER, stack.id)
    assert shared is not None and shared.share_item_id == items[0]
    gone = await repo.delete(OWNER, stack.id)
    assert gone is not None and gone.title == "Renamed" and len(gone.cards) == 1
    assert await repo.get(OWNER, stack.id) is None
    async with scoped_session(maker, OWNER) as s:
        left = await s.execute(
            text("SELECT count(*) FROM app.card_stack_cards WHERE stack_id = cast(:id AS uuid)"),
            {"id": stack.id},
        )
        assert left.scalar() == 0
    assert not await repo.rename(OWNER, stack.id, "x")


async def test_an_abandoned_upload_is_freed_a_day_on_unless_a_stack_holds_it(
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    from datetime import timedelta

    from jbrain.cards.uploads import record_upload, sweep_uploads
    from jbrain.storage import FsBlobStore

    blobs = FsBlobStore(tmp_path)
    general = scoped_owner("general")
    walked_away = await blobs.put(b"a clip nobody made a stack of")
    kept = await blobs.put(b"a clip that became a stack")
    fresh = await blobs.put(b"a clip uploaded a minute ago")
    for sha in (walked_away, kept, fresh):
        assert await record_upload(maker, general, blobs, sha, "video/mp4")
    await CardStackRepo(maker).create(
        general, title="t", source_kind="video", source_sha256s=[kept]
    )
    async with scoped_session(maker, OWNER) as s:
        await s.execute(
            text(
                "UPDATE app.card_uploads SET created_at = now() - interval '2 days'"
                " WHERE sha256 IN (:a, :b)"
            ),
            {"a": walked_away, "b": kept},
        )
    # While its row stands, an upload holds its bytes against any other free.
    async with scoped_session(maker, OWNER) as s:
        assert await free_unreferenced(s, blobs, [fresh]) == []
    assert await sweep_uploads(maker, OWNER, blobs) == [walked_away]
    assert not await blobs.exists(walked_away)
    assert await blobs.exists(kept) and await blobs.exists(fresh)
    assert await sweep_uploads(maker, OWNER, blobs, older_than=timedelta(0)) == [fresh]
    # Bytes freed before the row is written are asked for again, not recorded.
    assert not await record_upload(maker, general, blobs, walked_away, "video/mp4")


async def test_only_a_general_scope_sees_or_writes_uploads(
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    from jbrain.cards.uploads import record_upload
    from jbrain.storage import FsBlobStore

    blobs = FsBlobStore(tmp_path)
    sha = await blobs.put(b"a photo")
    assert await record_upload(maker, scoped_owner("general"), blobs, sha, "image/jpeg")
    dev_pid, dev_sid = await _device(maker, "phone")
    for ctx in (scoped_owner("health"), UNSCOPED, device_context(dev_pid, dev_sid)):
        async with scoped_session(maker, ctx) as s:
            seen = (await s.execute(text("SELECT count(*) FROM app.card_uploads"))).scalar_one()
            assert seen == 0, ctx
            gone = cast(CursorResult[Any], await s.execute(text("DELETE FROM app.card_uploads")))
            assert gone.rowcount == 0, ctx
        with pytest.raises(DBAPIError):
            await record_upload(maker, ctx, blobs, sha, "image/jpeg")
