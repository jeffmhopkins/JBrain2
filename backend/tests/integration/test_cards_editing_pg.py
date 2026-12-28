"""Editing a card stack end to end (docs/plans/CARD_VALUES_PLAN.md W3c): its name taken from its
best card, each card's source picture, a card deleted for good that a rescan leaves out, an
answer a rescan keeps, cards added without rescanning the rest, two stacks combined (the merged
one's page taken down, this one's marked out of date), and one card read again from a new
picture."""

import io
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain import queue
from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.cards.catalog import Lookup
from jbrain.cards.job import CARD_SCAN_KIND, CardScanJob
from jbrain.cards.pipeline import ScannedCard, ScanResult, SourceKind
from jbrain.cards.repo import CardStackRepo, auto_title
from jbrain.cards.trace import ScanTrace
from jbrain.config import Settings
from jbrain.db.session import scoped_session
from jbrain.llm import FakeLlmClient, LlmRouter
from jbrain.main import create_app
from jbrain.storage import FsBlobStore
from jbrain.worker import resolve_exec_context
from tests.conftest import docker_available
from tests.integration.test_card_stacks_rls import match, scanned
from tests.integration.test_rls import OWNER, database_url, scoped_owner  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

CLIP = b"\x00\x00\x00\x18ftypmp42" + b"\x02" * 2048


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


def _jpeg(color: str) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (63, 88), color).save(buf, format="JPEG")
    return buf.getvalue()


def _card(
    name: str, lookup: Lookup, *, still: bytes, number: str = "6/102", **over: object
) -> ScannedCard:
    card = scanned(name, lookup, crop=_jpeg("white"))
    return replace(card, read=replace(card.read, number=number, **over), still_jpeg=still)


class _Queued(CardScanJob):
    """The real job around canned scans, one per run, recording what each was given."""

    def __init__(self, *args: object, results: list[ScanResult | Exception]) -> None:
        super().__init__(*args)  # pyright: ignore[reportArgumentType]
        self.results = results
        self.seen: list[list[tuple[SourceKind, bytes | Path]]] = []

    async def _scan(
        self, sources: list[tuple[SourceKind, bytes | Path]], trace: ScanTrace, known: object = None
    ) -> ScanResult:
        self.seen.append(sources)
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


async def _run(job: _Queued, maker: async_sessionmaker) -> list[dict[str, object]]:
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        rows = (
            await s.execute(
                text(
                    "UPDATE app.jobs SET status = 'done' WHERE kind = :kind"
                    " AND status = 'queued' RETURNING id, payload, principal_id, domain_code"
                ),
                {"kind": CARD_SCAN_KIND},
            )
        ).all()
    assert rows, "a scan was queued"
    for row in rows:
        ctx = resolve_exec_context(
            queue.Job(
                id=str(row.id),
                kind=CARD_SCAN_KIND,
                payload=row.payload,
                attempts=0,
                max_attempts=1,
                principal_id=str(row.principal_id),
                domain_code=row.domain_code,
            )
        )
        await job.run(row.payload, ctx)
    return [dict(r.payload) for r in rows]


def _upload(client: TestClient, data: bytes, media_type: str) -> dict[str, str]:
    up = client.post("/api/cards/uploads", params={"media_type": media_type}, content=data)
    assert up.status_code == 201, up.text
    return {"sha256": up.json()["sha256"], "media_type": media_type}


async def test_editing_a_stack_keeps_the_owners_answers_and_deletions(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    tmp_path: Path,
) -> None:
    key = await service.rotate_owner_key(SqlAuthRepo(maker))
    app = create_app(
        Settings(secure_cookies=False, database_url=database_url, blob_dir=str(tmp_path))
    )
    blobs = FsBlobStore(tmp_path)
    router = LlmRouter({"local": FakeLlmClient([])}, {})
    red, blue, green = _jpeg("red"), _jpeg("blue"), _jpeg("green")
    gyarados = Lookup(match("base1-6", "Gyarados", 50.0))
    ask = Lookup(
        None,
        (match("a-1", "Mewtwo ex", 3.0), match("b-2", "Mewtwo ex", 9.0)),
        "more than one printing fits what was read",
    )
    first = ScanResult(
        cards=[
            _card("Gyarados", gyarados, still=red),
            _card("Mewtwo ex", ask, still=red, number="054/128"),
        ],
        frames=1,
        stills=1,
        reads=2,
    )
    with TestClient(app) as client:
        assert (
            client.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
        ).status_code == 204
        photo = _upload(client, red, "image/jpeg")
        made = client.post("/api/cards/stacks", json={"uploads": [photo]}).json()
        sid = made["id"]
        assert made["title"] == "New stack"
        job = _Queued(maker, blobs, router, results=[first])
        await _run(job, maker)

        got = client.get(f"/api/cards/stacks/{sid}").json()
        # Named after its best card, and each card keeps the picture it was read from.
        assert got["title"] == "Gyarados and 1 more"
        best, mewtwo = got["cards"]
        assert best["source_sha256"] == photo["sha256"]
        source = client.get(f"/api/cards/stacks/{sid}/sources/{best['source_sha256']}")
        assert source.status_code == 200 and source.content == red
        assert source.headers["content-type"] == "image/jpeg"
        assert client.get(f"/api/cards/stacks/{sid}/sources/{'0' * 64}").status_code == 404

        # The owner answers one card and deletes the other, which is then out of the total.
        picked = client.patch(
            f"/api/cards/stacks/{sid}/cards/{mewtwo['id']}", json={"catalog_id": "b-2"}
        ).json()
        assert picked["fixed"] is True
        after = client.delete(f"/api/cards/stacks/{sid}/cards/{best['id']}").json()
        assert [c["name"] for c in after["cards"]] == ["Mewtwo ex"]
        assert after["total_value"] == 9.0 and after["title"] == "Mewtwo ex"
        assert client.delete(f"/api/cards/stacks/{sid}/cards/{best['id']}").status_code == 404

        # Scanned again: the deleted card stays out and the answer is kept.
        assert client.post(f"/api/cards/stacks/{sid}/scan").status_code == 200
        job.results.append(first)
        await _run(job, maker)
        again = client.get(f"/api/cards/stacks/{sid}").json()
        (kept,) = again["cards"]
        assert kept["match"]["catalog_id"] == "b-2" and kept["fixed"] is True

        # Cards added: only the new photo is read, and the cards it had stay.
        more = _upload(client, blue, "image/jpeg")
        added = client.post(f"/api/cards/stacks/{sid}/add", json={"uploads": [more]})
        assert added.status_code == 200 and added.json()["status"] == "scanning"
        assert added.json()["source_count"] == 2
        assert (
            client.post(f"/api/cards/stacks/{sid}/add", json={"uploads": [more]}).status_code == 409
        )
        pikachu = Lookup(match("xy1-42", "Pikachu", 4.0))
        job.results.append(
            ScanResult(cards=[_card("Pikachu", pikachu, still=blue, number="42/146")], stills=1)
        )
        payloads = await _run(job, maker)
        assert payloads[0]["mode"] == "add"
        assert [k for k, _ in job.seen[-1]] == ["photo"] and job.seen[-1][0][1] == blue
        grown = client.get(f"/api/cards/stacks/{sid}").json()
        assert sorted(c["name"] for c in grown["cards"]) == ["Mewtwo ex", "Pikachu"]

        # A clip stack combined into this one: its cards and sources move, its page goes.
        clip = _upload(client, CLIP, "video/mp4")
        other = client.post("/api/cards/stacks", json={"uploads": [clip]}).json()
        eevee = Lookup(match("e-1", "Eevee", 2.0))
        job.results.append(ScanResult(cards=[_card("Eevee", eevee, still=green)], stills=1))
        await _run(job, maker)
        mine = client.post(f"/api/cards/stacks/{sid}/share").json()
        assert mine["share_url"] and mine["share_stale"] is False
        theirs = client.post(f"/api/cards/stacks/{other['id']}/share").json()
        assert theirs["share_url"]
        assert (
            client.post(f"/api/cards/stacks/{sid}/combine", json={"from_stack_id": sid}).status_code
            == 422
        )
        combined = client.post(
            f"/api/cards/stacks/{sid}/combine", json={"from_stack_id": other["id"]}
        ).json()
        assert sorted(c["name"] for c in combined["cards"]) == ["Eevee", "Mewtwo ex", "Pikachu"]
        assert combined["source_kind"] == "mixed" and combined["source_count"] == 3
        assert combined["share_stale"] is True
        assert client.get(f"/api/cards/stacks/{other['id']}").status_code == 404
        slug = theirs["share_url"].rstrip("/").rsplit("/", 1)[-1]
        assert client.get(f"/s/{slug}/").status_code == 404
        # Rebuilt, the page is current again.
        assert client.post(f"/api/cards/stacks/{sid}/share").json()["share_stale"] is False

        # One card read again from a new photo: its read and picture are replaced.
        card = next(c for c in combined["cards"] if c["name"] == "Pikachu")
        fresh = _upload(client, green, "image/jpeg")
        busy = client.post(
            f"/api/cards/stacks/{sid}/cards/{card['id']}/reread", json={"upload": fresh}
        )
        assert busy.status_code == 200 and busy.json()["rereading"] is True
        assert (
            client.post(f"/api/cards/stacks/{sid}/cards/{card['id']}/reread", json={})
        ).status_code == 409
        job.results.append(
            ScanResult(
                cards=[
                    _card("Raichu", pikachu, still=green, confidence=0.5),
                    _card("Pikachu", pikachu, still=green, number="42/146", condition="LP"),
                ],
                stills=1,
            )
        )
        payloads = await _run(job, maker)
        assert payloads[0] == {"stack_id": sid, "mode": "card", "card_id": card["id"]}
        assert job.seen[-1] == [("photo", green)]
        reread = next(
            c
            for c in client.get(f"/api/cards/stacks/{sid}").json()["cards"]
            if c["id"] == card["id"]
        )
        # The read of the same card, not the surer other one, and the new picture with it.
        assert reread["name"] == "Pikachu" and reread["condition"] == "LP"
        assert reread["rereading"] is False and reread["source_sha256"] == fresh["sha256"]

        # A read that fails says why on the card.
        client.post(f"/api/cards/stacks/{sid}/cards/{card['id']}/reread", json={})
        job.results.append(RuntimeError("no card was found in that picture"))
        await _run(job, maker)
        failed = next(
            c
            for c in client.get(f"/api/cards/stacks/{sid}").json()["cards"]
            if c["id"] == card["id"]
        )
        assert failed["rereading"] is False
        assert failed["reread_error"] == "no card was found in that picture"

        # Named by the owner, the stack keeps that name through later changes.
        client.patch(f"/api/cards/stacks/{sid}", json={"title": "Wife's binder"})
        client.delete(f"/api/cards/stacks/{sid}/cards/{card['id']}")
        assert client.get(f"/api/cards/stacks/{sid}").json()["title"] == "Wife's binder"


def test_a_stack_is_named_after_its_best_card() -> None:
    assert auto_title([]) == "New stack"


async def test_copies_deletions_and_a_read_left_hanging(
    maker: async_sessionmaker,
    tmp_path: Path,
) -> None:
    blobs = FsBlobStore(tmp_path)
    red, blue = _jpeg("red"), _jpeg("blue")
    sha = await blobs.put(red)
    new = await blobs.put(blue)
    repo = CardStackRepo(maker)
    ctx = scoped_owner("general")
    stack = await repo.create(OWNER, title="t", source_kind="photos", source_sha256s=[sha])
    other = await repo.create(OWNER, title="u", source_kind="photos", source_sha256s=[sha])
    eevee = Lookup(match("e-1", "Eevee", 2.0))
    copy = _card("Eevee", eevee, still=red)
    for target in (stack, other):
        await repo.save_scan(ctx, target.id, [(copy, None)], frames=1, stills=1, blobs=blobs)
    # A second copy added later is kept beside the first.
    await repo.save_scan(ctx, stack.id, [(copy, None)], frames=1, stills=1, append=True)
    first, second = (await repo.get(OWNER, stack.id) or stack).cards
    # Deleting one of two copies leaves the read off the gone list; deleting the last puts it on.
    await repo.delete_card(OWNER, stack.id, first.id)
    held = await repo.get(OWNER, stack.id)
    assert held is not None and held.gone == ()
    await repo.delete_card(OWNER, stack.id, second.id)
    emptied = await repo.get(OWNER, stack.id)
    assert emptied is not None and emptied.gone == (first.key,)
    # A copy bought again and added is a new card, gone list or not.
    await repo.save_scan(ctx, stack.id, [(copy, None)], frames=1, stills=1, append=True)
    readded = await repo.get(OWNER, stack.id)
    assert readded is not None and [c.name for c in readded.cards] == ["Eevee"]
    # ...and is off the gone list, so a full rescan keeps it.
    assert readded.gone == ()
    card = readded.cards[0]

    # A read again from a new picture says which picture it replaced; a second is refused
    # until the first has hung for two minutes; combining waits for it.
    started = await repo.start_reread(OWNER, stack.id, card.id, new, blobs=blobs)
    assert started is not None and started[1] == card.source_sha256
    assert await repo.start_reread(OWNER, stack.id, card.id, None) is None
    assert await repo.combine(OWNER, stack.id, other.id) is None
    # A scan of the stack waits for the read too.
    assert await repo.start_scan(OWNER, stack.id) is None
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        await s.execute(
            text(
                "UPDATE app.card_stack_cards SET reread_at = now() - interval '5 minutes'"
                " WHERE id = cast(:id AS uuid)"
            ),
            {"id": card.id},
        )
    again = await repo.start_reread(OWNER, stack.id, card.id, None)
    assert again is not None and again[1] is None
    with pytest.raises(LookupError):
        await repo.start_reread(OWNER, other.id, other.id, "0" * 64, blobs=blobs)
    # Finished, the read is settled, and a second finish of the same read changes nothing.
    fresh = _card("Eevee", eevee, still=blue, condition="LP")
    assert await repo.finish_reread(OWNER, stack.id, card.id, fresh, crop_sha256=None) is None
    done = await repo.get(OWNER, stack.id)
    assert done is not None and done.cards[0].fixed and not done.cards[0].rereading
    assert done.cards[0].condition == "LP"
    assert await repo.finish_reread(OWNER, stack.id, card.id, fresh, crop_sha256=None) is None
    assert await repo.combine(OWNER, stack.id, other.id) is not None


async def test_a_graded_copy_is_priced_at_its_grade_and_keeps_it_through_a_rescan(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    tmp_path: Path,
) -> None:
    import httpx

    from jbrain.cards.catalog import Price
    from jbrain.cards.graded import Graded, GradedPrices, GradePrice

    blobs = FsBlobStore(tmp_path)
    red = _jpeg("red")
    sha = await blobs.put(red)
    repo = CardStackRepo(maker)
    ctx = scoped_owner("general")
    stack = await repo.create(OWNER, title="t", source_kind="photos", source_sha256s=[sha])
    priced = replace(
        match("u-1", "Umbreon ex", 1000.0),
        price=Price("tcgplayer", "holofoil", "USD", 1000.0, None, None, product_id="610516"),
    )
    slab = _card("Umbreon ex", Lookup(priced), still=red, slab_company="PSA", slab_grade="9")
    raw = _card("Eevee", Lookup(match("e-1", "Eevee", 2.0)), still=red, number="1/10")
    await repo.save_scan(ctx, stack.id, [(slab, None), (raw, None)], frames=1, stills=1)
    got = await repo.get(OWNER, stack.id)
    assert got is not None
    umbreon = next(c for c in got.cards if c.name == "Umbreon ex")
    # Read off the label; no graded prices yet, so no price at all rather than the raw one.
    assert umbreon.grade == ("PSA", "9") and umbreon.value is None
    assert got.total_value == 2.0

    asked: list[str] = []

    def tracker(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url.params.get("tcgPlayerId")))
        sales = {
            "psa10": {"count": 9, "medianPrice": 300.0},
            "psa9": {"count": 4, "medianPrice": 70.0},
        }
        return httpx.Response(
            200, json={"data": {"tcgPlayerId": "610516", "ebay": {"salesByGrade": sales}}}
        )

    async def key() -> str:
        return "k"

    owner_key = await service.rotate_owner_key(SqlAuthRepo(maker))
    app = create_app(
        Settings(secure_cookies=False, database_url=database_url, blob_dir=str(tmp_path))
    )
    with TestClient(app) as client:
        app.state.graded_prices = GradedPrices(key, transport=httpx.MockTransport(tracker))
        login = client.post("/api/auth/session", json={"owner_key": owner_key, "device_label": "t"})
        assert login.status_code == 204
        url = f"/api/cards/stacks/{stack.id}/cards/{umbreon.id}"
        # A tracker that is spent or down leaves the answer saved and the card unpriced.
        for status in (429, 500):
            app.state.graded_prices = GradedPrices(
                key, transport=httpx.MockTransport(lambda _r, s=status: httpx.Response(s))
            )
            down = client.patch(url, json={"grade_company": "PSA", "grade": "10"})
            assert down.status_code == 200 and down.json()["value"] is None
        app.state.graded_prices = GradedPrices(key, transport=httpx.MockTransport(tracker))
        assert client.patch(url, json={"grade_company": "PSA"}).status_code == 422
        assert client.patch(url, json={"grade_company": "PSA", "grade": "11"}).status_code == 422
        both = {"grade_company": "PSA", "grade": "10", "raw": True}
        assert client.patch(url, json=both).status_code == 422
        # The owner says it is a PSA 10: graded prices are asked for by product id, once.
        out = client.patch(url, json={"grade_company": "PSA", "grade": "10"}).json()
        assert (out["grade_company"], out["grade"], out["value"]) == ("PSA", "10", 300.0)
        assert out["currency"] == "USD" and out["fixed"] is True
        assert [g["grade"] for g in out["match"]["graded"]] == ["10", "9"]
        assert asked == ["610516"]
        # Fresh prices are not asked for again; raw goes back to the raw price.
        again = client.patch(url, json={"grade_company": "PSA", "grade": "9"}).json()
        assert again["value"] == 70.0 and asked == ["610516"]
        back = client.patch(url, json={"raw": True}).json()
        assert back["grade"] is None and back["value"] == 1000.0
        client.patch(url, json={"grade_company": "PSA", "grade": "10"})

    # A rescan keeps the owner's grade and the graded prices already asked for.
    plain = _card("Umbreon ex", Lookup(priced), still=red)
    await repo.save_scan(ctx, stack.id, [(plain, None), (raw, None)], frames=1, stills=1)
    kept = await repo.get(OWNER, stack.id)
    assert kept is not None
    again_card = next(c for c in kept.cards if c.name == "Umbreon ex")
    assert again_card.grade == ("PSA", "10") and again_card.value == 300.0
    assert kept.total_value == 302.0
    # Prices for a printing it is no longer matched to do not land.
    stale = Graded("610516", "2026-12-28T00:00:00+00:00", (GradePrice("PSA", "10", 1.0, 1),))
    assert await repo.set_graded(OWNER, stack.id, again_card.id, "other-id", stale) is None
    # The database refuses half a grade.
    with pytest.raises(Exception, match="card_stack_cards_grade_check"):
        async with scoped_session(maker, ctx) as session:
            await session.execute(
                text("UPDATE app.card_stack_cards SET grade = NULL WHERE id = cast(:id AS uuid)"),
                {"id": again_card.id},
            )


async def test_the_owner_says_which_finish_a_copy_is_and_a_rescan_keeps_it(
    maker: async_sessionmaker,
    tmp_path: Path,
) -> None:
    from jbrain.cards.catalog import pick_price

    blobs = FsBlobStore(tmp_path)
    red = _jpeg("red")
    sha = await blobs.put(red)
    repo = CardStackRepo(maker)
    ctx = scoped_owner("general")
    stack = await repo.create(OWNER, title="t", source_kind="photos", source_sha256s=[sha])
    pricing = {
        "tcgplayer": {
            "unit": "USD",
            "holofoil": {"marketPrice": 4.0},
            "reverse-holofoil": {"marketPrice": 1.5},
        }
    }
    priced = replace(match("e-1", "Eevee", 0.0), price=pick_price(pricing, first_edition=False))
    eevee = _card("Eevee", Lookup(priced), still=red, finish="holo")
    await repo.save_scan(ctx, stack.id, [(eevee, None)], frames=1, stills=1)
    (card,) = (await repo.get(OWNER, stack.id) or stack).cards
    assert card.finish == "holo" and card.value == 4.0
    fixed = await repo.update_card(OWNER, stack.id, card.id, finish="reverse_holo")
    assert fixed is not None and fixed.finish == "reverse_holo" and fixed.value == 1.5
    with pytest.raises(ValueError, match="finish"):
        await repo.update_card(OWNER, stack.id, card.id, finish="glitter")
    # The rescan reads it as a holo again; the owner's answer stands, at its own price.
    await repo.save_scan(ctx, stack.id, [(eevee, None)], frames=1, stills=1)
    (again,) = (await repo.get(OWNER, stack.id) or stack).cards
    assert again.finish == "reverse_holo" and again.value == 1.5
    # A reread that can't see the finish keeps the owner's, priced as it.
    assert await repo.start_reread(OWNER, stack.id, again.id, None) is not None
    blind = _card("Eevee", Lookup(priced), still=red, finish="unknown")
    await repo.finish_reread(OWNER, stack.id, again.id, blind, crop_sha256=None)
    (reread,) = (await repo.get(OWNER, stack.id) or stack).cards
    assert reread.finish == "reverse_holo" and reread.value == 1.5
