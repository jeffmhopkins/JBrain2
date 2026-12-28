"""Food tracker F4 end to end against real Postgres (docs/plans/FOOD_TRACKER_PLAN.md F4):
approve before log with the meal's note held out of ingest, favorites, the Log tab's
read, fixing a weigh-in, and migration 0394's backfill and downgrade."""

import importlib.util
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import ModuleType

import pytest
import sqlalchemy
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain import queue
from jbrain.db.session import scoped_session
from jbrain.food import repo as food_repo
from jbrain.food.repo import FoodRepo
from jbrain.ingest.pipeline import IngestPipeline
from jbrain.notes.repo import SqlNotesRepo
from jbrain.notes.service import NoteUpdate
from jbrain.storage import FsBlobStore
from jbrain.workflow.dispatcher import WouldEnqueue, _already_active
from tests.conftest import docker_available
from tests.integration.test_food_api_pg import ANSWER, _client, _count, _jpeg, _run_estimates
from tests.integration.test_food_api_pg import maker as maker  # noqa: F401
from tests.integration.test_rls import (  # noqa: F401
    OWNER,
    _admin_url,
    _Cluster,
    _pg_cluster,
    database_url,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

# Days of their own for the tests that need an empty span (the database is shared), inside the
# year back a meal time may reach.
TODAY = datetime.now(UTC).date()
TREND_DAY = TODAY - timedelta(days=250)
LOG_DAY = TODAY - timedelta(days=320)
SHOWN = TODAY - timedelta(days=7)
DAY = {"date": SHOWN.isoformat(), "tz_offset_minutes": -360}
MORNING = f"{SHOWN}T08:15:00-06:00"


def _iso(d: date, days: int = 0) -> str:
    return (d + timedelta(days=days)).isoformat()


def _photo_meal(client, eaten_at: str = MORNING) -> dict:  # noqa: ANN001
    out = client.post(
        "/api/food/meals",
        data={"client_id": f"m-{uuid.uuid4()}", "eaten_at": eaten_at, "tz_offset_minutes": "-360"},
        files={"photo": ("plate.jpg", _jpeg(), "image/jpeg")},
    )
    assert out.status_code == 201, out.text
    return out.json()


async def _state(maker: async_sessionmaker, note_id: str) -> str:
    async with scoped_session(maker, OWNER) as s:
        return (
            await s.execute(
                text("SELECT ingest_state FROM app.notes WHERE id = :i"), {"i": note_id}
            )
        ).scalar_one()


async def test_a_held_note_stays_out_of_ingest_and_out_of_view(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        meal = _photo_meal(client)
        note_id = meal["note_id"]
        assert await _state(maker, note_id) == "held"
        # Neither safety net enqueues it: the sweep keys on pending, and a re-delivered
        # note.created is skipped by the dispatcher's state check.
        await queue.backfill_pending_notes(maker, queue.SYSTEM_CTX)
        jobs = (
            "SELECT count(*) FROM app.jobs WHERE kind = 'ingest_note' AND payload->>'note_id' = :n"
        )
        assert await _count(maker, jobs, n=note_id) == 0
        would = WouldEnqueue(
            kind="ingest_note",
            payload={"note_id": note_id},
            principal_id="p",
            domain_code="general",
            trigger_id="t",
            pipeline="ingest",
        )
        assert await _already_active(maker, would)
        # A job queued by any other path is refused by the handler itself.
        await IngestPipeline(maker, FsBlobStore(tmp_path)).ingest_note({"note_id": note_id})
        assert await _state(maker, note_id) == "held"
        chunks = "SELECT count(*) FROM app.chunks WHERE note_id = :n"
        assert await _count(maker, chunks, n=note_id) == 0

        # Edits, an added answer and a domain move all keep it held.
        notes = SqlNotesRepo(maker)
        await notes.update_note(OWNER, note_id, NoteUpdate(body="eggs, edited"))
        assert await _state(maker, note_id) == "held"
        await notes.append_clarification(OWNER, note_id, question="How many?", answer="Two")
        assert await _state(maker, note_id) == "held"
        await IngestPipeline(maker, FsBlobStore(tmp_path)).ingest_note({"note_id": note_id})
        assert await _count(maker, chunks, n=note_id) == 0
        await notes.update_note(OWNER, note_id, NoteUpdate(domain="health"))
        assert await _state(maker, note_id) == "held"

        # Out of the note stream, the notes API and the agent's note read.
        listed = await notes.list_notes(OWNER, limit=50, before=None)
        assert note_id not in {n.id for n in listed}
        assert client.get(f"/api/notes/{note_id}").status_code == 404
        assert await notes.get_note(OWNER, note_id) is None
        assert await notes.get_note(OWNER, note_id, include_held=True) is not None
        # No other notes route reaches it either: edit, thread, re-analysis, a new file.
        assert client.patch(f"/api/notes/{note_id}", json={"body": "x"}).status_code == 404
        assert client.get(f"/api/notes/{note_id}/thread").status_code == 404
        assert client.post(f"/api/notes/{note_id}/analyze").status_code == 404
        upload = client.post(
            f"/api/notes/{note_id}/attachments", files={"file": ("a.txt", b"x", "text/plain")}
        )
        assert upload.status_code == 404
        # Its photo is served to the Food page, but not analyzed before the meal is logged.
        photo = meal["photo_attachment_id"]
        assert client.get(f"/api/attachments/{photo}").status_code == 200
        assert client.post(f"/api/attachments/{photo}/analyze").status_code == 404
        ocr = (
            "SELECT count(*) FROM app.jobs WHERE kind = 'ocr_attachment'"
            " AND payload->>'attachment_id' = :a"
        )
        assert await _count(maker, ocr, a=photo) == 0
        assert await _state(maker, note_id) == "held"
        assert client.get("/api/notes").status_code == 200
        assert note_id not in {n["id"] for n in client.get("/api/notes").json()["notes"]}

        # Discard deletes a held note, with nothing derived from it to purge.
        assert client.delete(f"/api/food/meals/{meal['id']}").status_code == 204
        assert await _count(maker, chunks, n=note_id) == 0
        facts = "SELECT count(*) FROM app.facts WHERE note_id = :n"
        assert await _count(maker, facts, n=note_id) == 0
    finally:
        client.__exit__(None, None, None)


async def test_approve_refuses_a_meal_that_counts_nothing(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        meal = _photo_meal(client)
        approve = f"/api/food/meals/{meal['id']}/approve"
        assert client.post(approve).status_code == 409  # still counting
        await _run_estimates(maker, tmp_path, '{"items": []}')
        assert client.get(f"/api/food/meals/{meal['id']}").json()["status"] == "ready"
        assert client.post(approve).status_code == 409  # nothing in it

        failed = _photo_meal(client)
        async with scoped_session(maker, OWNER) as s:
            await s.execute(
                text("UPDATE app.food_meals SET status = 'failed' WHERE id = :i"),
                {"i": failed["id"]},
            )
        assert client.post(f"/api/food/meals/{failed['id']}/approve").status_code == 409
        # Filled in by hand (water: one 0 kcal line), the owner's count is logged.
        client.post(f"/api/food/meals/{failed['id']}/items", json={"name": "Water", "kcal": 0})
        logged = client.post(f"/api/food/meals/{failed['id']}/approve")
        assert logged.status_code == 200, logged.text
        assert logged.json()["status"] == "ready" and logged.json()["kcal"] == 0.0
        announced = (
            "SELECT domain_code FROM app.events WHERE type = 'note.created'"
            " AND payload->>'note_id' = :n"
        )
        async with scoped_session(maker, OWNER) as s:
            domains = (
                (await s.execute(text(announced), {"n": logged.json()["note_id"]})).scalars().all()
            )
        assert domains == ["general"]
        assert client.post(f"/api/food/meals/{uuid.uuid4()}/approve").status_code == 404
    finally:
        client.__exit__(None, None, None)


async def test_an_unapproved_meal_counts_in_no_total_or_trend(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        # A date of its own (the database is shared), read through the repo: /trends only
        # reaches back from today.
        meal = _photo_meal(client, f"{TREND_DAY}T08:15:00-06:00")
        await _run_estimates(maker, tmp_path, ANSWER)
        repo = FoodRepo(maker)
        day = (await repo.trends(OWNER, TREND_DAY, 7, -360)).days[-1]
        assert not day.kcal and day.meals == 0
        client.post(f"/api/food/meals/{meal['id']}/approve")
        day = (await repo.trends(OWNER, TREND_DAY, 7, -360)).days[-1]
        assert day.kcal == 290.0 and day.meals == 1
    finally:
        client.__exit__(None, None, None)


async def test_favourites_round_trip(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        meal = _photo_meal(client)
        await _run_estimates(maker, tmp_path, ANSWER)
        # A placeholder line is added as typed: no usual is matched, made or counted.
        plain = client.post(
            f"/api/food/meals/{meal['id']}/items",
            json={"name": "Something else", "kcal": 0, "plain": True},
        ).json()
        extra = [i for i in plain["items"] if i["name"] == "Something else"]
        assert [i["source"] for i in extra] == ["owner"]
        client.delete(f"/api/food/items/{extra[0]['id']}")
        make = {"meal_id": meal["id"], "name": "Big breakfast"}
        # Only a logged meal can be a favorite.
        assert client.post("/api/food/favourites", json=make).status_code == 409
        client.post(f"/api/food/meals/{meal['id']}/approve")
        made = client.post("/api/food/favourites", json=make)
        assert made.status_code == 201, made.text
        fav = made.json()
        assert fav["kcal"] == 290.0 and [i["name"] for i in fav["items"]] == ["fried eggs", "toast"]
        # The meal it was made from is left as it was: the phone matches it by its lines.
        source = client.get(f"/api/food/meals/{meal['id']}").json()
        assert source["favourite"] is False and source["favourite_id"] is None
        # Each line is remembered as a usual too, so a later photo is counted the same way.
        usuals = {u["name"]: u for u in client.get("/api/food/usuals").json()}
        assert set(usuals) == {"fried eggs", "toast"}
        # A second favorite of the same lines neither counts nor rewrites those usuals.
        second = client.post("/api/food/favourites", json={**make, "name": "Fry-up again"})
        assert second.status_code == 201, second.text
        assert {u["name"]: u for u in client.get("/api/food/usuals").json()} == usuals
        client.delete(f"/api/food/favourites/{second.json()['id']}")
        # Names are unique case-blind.
        dup = {"meal_id": meal["id"], "name": "BIG breakfast"}
        assert client.post("/api/food/favourites", json=dup).status_code == 409
        assert client.post("/api/food/favourites", json={**make, "name": " "}).status_code == 422

        renamed = client.patch(f"/api/food/favourites/{fav['id']}", json={"name": "Usual fry-up"})
        assert renamed.json()["name"] == "Usual fry-up"

        # One tap logs it at once, approved, idempotent on its client_id.
        body = {"client_id": f"f-{uuid.uuid4()}", "eaten_at": MORNING, "tz_offset_minutes": -360}
        logged = client.post(f"/api/food/favourites/{fav['id']}/log", json=body)
        assert logged.status_code == 201, logged.text
        again = client.post(f"/api/food/favourites/{fav['id']}/log", json=body)
        assert again.json()["id"] == logged.json()["id"]
        out = logged.json()
        assert out["status"] == "ready" and out["approved_at"] is not None and out["kcal"] == 290.0
        assert out["favourite_id"] == fav["id"]
        announced = (
            "SELECT count(*) FROM app.events WHERE type = 'note.created'"
            " AND payload->>'note_id' = :n"
        )
        assert await _count(maker, announced, n=out["note_id"]) == 1
        note = client.get(f"/api/notes/{out['note_id']}").json()
        assert note["body"] == "Usual fry-up (favorite): fried eggs 100 g, toast 40 g"
        listed = client.get("/api/food/favourites").json()
        assert [(f["name"], f["times_used"]) for f in listed] == [("Usual fry-up", 1)]
        day = client.get("/api/food/day", params=DAY).json()
        assert day["totals"]["kcal"] == 580.0

        # Undo is the meal delete.
        assert client.delete(f"/api/food/meals/{out['id']}").status_code == 204
        assert client.get("/api/food/day", params=DAY).json()["totals"]["kcal"] == 290.0

        # A favorite outside the log's domain logs its note where its meal goes.
        async with scoped_session(maker, OWNER) as s:
            await s.execute(
                text("UPDATE app.food_favourites SET domain_code = 'health' WHERE id = :f"),
                {"f": fav["id"]},
            )
        moved = client.post(
            f"/api/food/favourites/{fav['id']}/log", json={"client_id": f"f-{uuid.uuid4()}"}
        ).json()
        where = (
            "SELECT n.domain_code || '/' || m.domain_code FROM app.food_meals m"
            " JOIN app.notes n ON n.id = m.source_note_id WHERE m.id = :m"
        )
        async with scoped_session(maker, OWNER) as s:
            pair = (await s.execute(text(where), {"m": moved["id"]})).scalar_one()
        assert pair == "health/health"
        client.delete(f"/api/food/meals/{moved['id']}")

        kept = client.post(
            f"/api/food/favourites/{fav['id']}/log", json={"client_id": f"f-{uuid.uuid4()}"}
        ).json()
        assert kept["favourite_id"] == fav["id"]
        assert client.delete(f"/api/food/favourites/{fav['id']}").status_code == 204
        assert client.delete(f"/api/food/favourites/{fav['id']}").status_code == 404
        # Gone, so the meal logged from it no longer names it (ON DELETE SET NULL).
        after = client.get(f"/api/food/meals/{kept['id']}").json()
        assert after["favourite"] is False and after["favourite_id"] is None
        gone = {"client_id": f"f-{uuid.uuid4()}"}
        assert client.post(f"/api/food/favourites/{fav['id']}/log", json=gone).status_code == 404
        lines = "SELECT count(*) FROM app.food_favourite_items WHERE favourite_id = :f"
        assert await _count(maker, lines, f=fav["id"]) == 0
    finally:
        client.__exit__(None, None, None)


async def test_the_log_reads_days_newest_first_with_filters(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        # Dates no other test logs on: the database is shared across this module.
        waiting = _photo_meal(client, f"{LOG_DAY}T08:15:00-06:00")
        early = _photo_meal(client, f"{_iso(LOG_DAY, -19)}T12:00:00-06:00")
        await _run_estimates(maker, tmp_path, ANSWER)
        client.post(f"/api/food/meals/{early['id']}/approve")
        weight = client.post(
            "/api/food/weight",
            json={
                "client_id": f"w-{uuid.uuid4()}",
                "value": 183.4,
                "unit": "lb",
                "measured_at": f"{_iso(LOG_DAY, -1)}T13:00:00+00:00",
            },
        ).json()
        params = {"before": _iso(LOG_DAY, 1), "days": 14, "tz_offset_minutes": -360}
        log = client.get("/api/food/log", params=params).json()
        assert [d["date"] for d in log["days"]] == [_iso(LOG_DAY), _iso(LOG_DAY, -1)]
        assert [m["id"] for m in log["days"][0]["meals"]] == [waiting["id"]]
        assert [w["id"] for w in log["days"][1]["weights"]] == [weight["id"]]
        # Something older is logged, so the page offers to go on from that day.
        assert log["next_before"] == _iso(LOG_DAY, -18)
        older = client.get("/api/food/log", params={**params, "before": log["next_before"]}).json()
        assert [m["id"] for d in older["days"] for m in d["meals"]] == [early["id"]]
        assert older["next_before"] is None

        review = client.get("/api/food/log", params={**params, "kinds": "review"}).json()
        assert [m["id"] for d in review["days"] for m in d["meals"]] == [waiting["id"]]
        # Each filter pages by its own entries: the older logged meal is not a review's.
        assert review["next_before"] is None
        meals = client.get("/api/food/log", params={**params, "kinds": "meal"}).json()
        assert meals["days"] == []
        weights = client.get("/api/food/log", params={**params, "kinds": "weight"}).json()
        assert [d["date"] for d in weights["days"]] == [_iso(LOG_DAY, -1)]
        # No night is on record in this window, so the sleep filter reads an empty log.
        nights = client.get("/api/food/log", params={**params, "kinds": "sleep"}).json()
        assert nights["days"] == [] and nights["next_before"] is None
        assert client.get("/api/food/log", params={**params, "kinds": "steps"}).status_code == 422
    finally:
        client.__exit__(None, None, None)


async def test_fixing_a_weigh_in_keeps_its_note_in_step(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        entry = client.post(
            "/api/food/weight",
            json={"client_id": f"w-{uuid.uuid4()}", "value": 183.4, "unit": "lb"},
        ).json()
        fixed = client.patch(f"/api/food/weight/{entry['id']}", json={"value": 138.4})
        assert fixed.status_code == 200, fixed.text
        assert fixed.json()["value"] == 138.4 and fixed.json()["unit"] == "lb"
        note = client.get(f"/api/notes/{entry['note_id']}").json()
        assert note["body"] == "Weight 138.4 lb"
        assert await _state(maker, entry["note_id"]) == "pending"
        jobs = (
            "SELECT count(*) FROM app.jobs WHERE kind = 'ingest_note' AND payload->>'note_id' = :n"
        )
        assert await _count(maker, jobs, n=entry["note_id"]) >= 1
        kg = client.patch(f"/api/food/weight/{entry['id']}", json={"unit": "kg", "value": 62.8})
        assert client.get(f"/api/notes/{entry['note_id']}").json()["body"] == "Weight 62.8 kg"
        assert kg.json()["unit"] == "kg"
        assert client.patch(f"/api/food/weight/{entry['id']}", json={"value": 1}).status_code == 422
        assert (
            client.patch(f"/api/food/weight/{uuid.uuid4()}", json={"value": 80}).status_code == 404
        )

        # A note the owner has answered on is more than its reading: not rewritten here.
        await SqlNotesRepo(maker).append_clarification(
            OWNER, entry["note_id"], question="Before breakfast?", answer="Yes"
        )
        assert (
            client.patch(f"/api/food/weight/{entry['id']}", json={"value": 80}).status_code == 409
        )
    finally:
        client.__exit__(None, None, None)


_MIGRATION = (
    Path(__file__).parents[2] / "migrations" / "versions" / "0394_food_approve_favourites.py"
)


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_the_migration_backfills_approval_and_downgrades_with_rows(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
    _pg_cluster: _Cluster,  # noqa: F811
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        waiting = _photo_meal(client)
        await _run_estimates(maker, tmp_path, ANSWER)
        logged = _photo_meal(client)
        await _run_estimates(maker, tmp_path, ANSWER)
        client.post(f"/api/food/meals/{logged['id']}/approve")
        client.post("/api/food/favourites", json={"meal_id": logged["id"], "name": "Fry-up"})
    finally:
        client.__exit__(None, None, None)
    module = _load("migration_0394_pg", _MIGRATION)
    # 0396 keys meals to favorites, so it steps aside first and comes back after.
    later = _load("migration_0396_pg", _MIGRATION.with_name("0396_food_meal_provenance.py"))
    dbname = database_url.rsplit("/", 1)[-1]
    engine = sqlalchemy.create_engine(_admin_url(_pg_cluster, dbname, driver="psycopg"))
    try:
        with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
            later.downgrade()
            module.downgrade()
            # Back under F1 every meal is logged, so the waiting one's note ingests.
            state = conn.execute(
                text("SELECT ingest_state FROM app.notes WHERE id = :i"),
                {"i": waiting["note_id"]},
            ).scalar_one()
            assert state == "pending"
            module.upgrade()
            # Every meal already on the log is backfilled as approved.
            unapproved = conn.execute(
                text("SELECT count(*) FROM app.food_meals WHERE approved_at IS NULL")
            ).scalar_one()
            assert unapproved == 0
            assert conn.execute(text("SELECT count(*) FROM app.food_favourites")).scalar_one() == 0
            later.upgrade()
    finally:
        engine.dispose()


async def test_favourites_stop_at_the_cap(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        meal = _photo_meal(client)
        await _run_estimates(maker, tmp_path, ANSWER)
        client.post(f"/api/food/meals/{meal['id']}/approve")
        held = await _count(maker, "SELECT count(*) FROM app.food_favourites")
        monkeypatch.setattr(food_repo, "MAX_FAVOURITES", held + 1)
        first = client.post("/api/food/favourites", json={"meal_id": meal["id"], "name": "Cap 1"})
        assert first.status_code == 201, first.text
        over = client.post("/api/food/favourites", json={"meal_id": meal["id"], "name": "Cap 2"})
        assert over.status_code == 409
        assert "delete one first" in over.json()["detail"]
        client.delete(f"/api/food/favourites/{first.json()['id']}")
    finally:
        client.__exit__(None, None, None)
