"""The /api/food surface end to end against real Postgres, with the vision call faked:
capture, the estimate job, the owner's fixes, Today, weigh-ins, usuals, and that a
meal's or weigh-in's rows die with its note and move with its domain
(docs/plans/FOOD_TRACKER_PLAN.md §3-5)."""

import asyncio
import io
import json
import uuid
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain import model_calls, queue
from jbrain.analysis.purge import backfill_deleted_note_artifacts, purge_note_artifacts
from jbrain.api import food as food_api
from jbrain.api.notes import get_session_maker
from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.config import Settings
from jbrain.db.session import scoped_session
from jbrain.food.estimate import FOOD_ESTIMATE_KIND, MEAL_TASK, FoodEstimator
from jbrain.food.repo import FoodConflict, FoodRepo
from jbrain.llm import FakeLlmClient, LlmRouter
from jbrain.llm.types import LlmTurn
from jbrain.main import create_app
from jbrain.notes.repo import SqlNotesRepo
from jbrain.storage import FsBlobStore
from jbrain.worker import resolve_exec_context
from tests.conftest import docker_available
from tests.integration.test_analysis_rls import HEALTH_ONLY
from tests.integration.test_rls import OWNER, database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

# A week back, inside the year a meal time may reach, so the tests never age out.
SHOWN = (datetime.now(UTC).date() - timedelta(days=7)).isoformat()
SHOWN_NEXT = (datetime.now(UTC).date() - timedelta(days=6)).isoformat()

ANSWER = {
    "items": [
        {
            "name": "fried eggs",
            "grams": 100,
            "kcal": 180,
            "protein_g": 12,
            "carbs_g": 1,
            "fat_g": 14,
            "usual": None,
        },
        {
            "name": "toast",
            "grams": 40,
            "kcal": 110,
            "protein_g": 4,
            "carbs_g": 20,
            "fat_g": 2,
            "usual": None,
        },
    ]
}


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (16, 16), "yellow").save(buf, format="JPEG")
    return buf.getvalue()


async def _client(url: str, maker: async_sessionmaker, tmp_path: Path) -> TestClient:
    key = await service.rotate_owner_key(SqlAuthRepo(maker))
    app = create_app(Settings(secure_cookies=False, database_url=url, blob_dir=str(tmp_path)))
    client = TestClient(app)
    client.__enter__()
    login = client.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
    assert login.status_code == 204
    return client


async def _run_estimates(
    maker: async_sessionmaker,
    tmp_path: Path,
    answer: dict[str, Any] | str,
    *,
    turns: Sequence[LlmTurn] = (),
    **references: Any,
) -> FakeLlmClient:
    """Run every queued estimate the way the worker would: under the job's own narrowed
    scope, against the same blob directory the API wrote the photo to. `turns` script the
    tool loop's model, `references` its food tables and web search (F8b)."""
    fake = FakeLlmClient([answer if isinstance(answer, str) else json.dumps(answer)], turns=turns)
    router = LlmRouter({"local": fake}, {MEAL_TASK: ("local", "test-vision")})
    estimator = FoodEstimator(maker, FsBlobStore(tmp_path), router, **references)
    # The router logs each call through a process-wide writer the app wired to ITS engine,
    # whose connections belong to the app's event loop; point it at this loop's engine,
    # as the worker process would have its own.
    model_calls.configure(maker, source="worker")
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        rows = (
            await s.execute(
                text(
                    "UPDATE app.jobs SET status = 'done' WHERE kind = :kind"
                    " AND status = 'queued' RETURNING id, payload, principal_id, domain_code"
                ),
                {"kind": FOOD_ESTIMATE_KIND},
            )
        ).all()
    for row in rows:
        job = queue.Job(
            id=str(row.id),
            kind=FOOD_ESTIMATE_KIND,
            payload=row.payload,
            attempts=0,
            max_attempts=1,
            principal_id=str(row.principal_id) if row.principal_id else None,
            domain_code=row.domain_code,
        )
        ctx = resolve_exec_context(job)
        assert ctx.owner_scoped and tuple(ctx.domain_scopes) == ("general",)
        await estimator.estimate(job.payload, ctx)
    model_calls.reset()
    return fake


async def _count(maker: async_sessionmaker, sql: str, **params: Any) -> int:
    async with scoped_session(maker, OWNER) as s:
        return (await s.execute(text(sql), params)).scalar_one()


async def test_photo_meal_round_trip(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        form = {
            "client_id": f"meal-{uuid.uuid4()}",
            "tz_offset_minutes": "-360",
            "eaten_at": f"{SHOWN}T08:15:00-06:00",
        }
        files = {"photo": ("plate.jpg", _jpeg(), "image/jpeg")}
        created = client.post("/api/food/meals", data=form, files=files)
        assert created.status_code == 201, created.text
        meal = created.json()
        assert meal["status"] == "estimating"
        assert meal["meal_label"] == "breakfast"
        assert meal["photo_attachment_id"] is not None
        assert meal["note_text"] is None and meal["items"] == []

        # The note behind it is a general note held out of ingest and the notes API until
        # the owner approves the meal.
        assert client.get(f"/api/notes/{meal['note_id']}").status_code == 404
        async with scoped_session(maker, OWNER) as s:
            row = (
                await s.execute(
                    text(
                        "SELECT domain_code, destination, body, ingest_state,"
                        " (SELECT count(*) FROM app.attachments a WHERE a.note_id = n.id) AS n"
                        " FROM app.notes n WHERE id = :i"
                    ),
                    {"i": meal["note_id"]},
                )
            ).one()
        assert (row.domain_code, row.destination, row.body) == ("general", "Food", "Meal photo")
        assert row.ingest_state == "held" and row.n == 1

        # The outbox retrying the same capture gets the same meal, not a second one.
        again = client.post("/api/food/meals", data=form, files=files)
        assert again.json()["id"] == meal["id"]

        fake = await _run_estimates(maker, tmp_path, ANSWER)
        assert len(fake.calls) == 1 and len(fake.calls[0]["images"]) == 1
        ready = client.get(f"/api/food/meals/{meal['id']}").json()
        assert ready["status"] == "ready"
        assert [i["name"] for i in ready["items"]] == ["fried eggs", "toast"]
        assert ready["kcal"] == 290.0 and ready["protein_g"] == 16.0

        eggs, toast = ready["items"]
        # Fix a line: grams rescale at the line's own density, and the totals follow.
        fixed = client.patch(f"/api/food/items/{eggs['id']}", json={"grams": 150}).json()
        line = fixed["items"][0]
        assert line["grams"] == 150.0 and line["kcal"] == 270.0 and line["fat_g"] == 21.0
        assert line["source"] == "owner" and fixed["kcal"] == 380.0

        renamed = client.patch(
            f"/api/food/items/{toast['id']}",
            json={"name": "Sourdough toast", "kcal": 120, "remember": True},
        ).json()
        assert renamed["items"][1]["name"] == "Sourdough toast"
        assert renamed["kcal"] == 390.0
        usuals = client.get("/api/food/usuals").json()
        assert [(u["name"], u["kcal"], u["times_used"]) for u in usuals] == [
            ("Sourdough toast", 120.0, 1)
        ]
        assert client.patch(f"/api/food/items/{toast['id']}", json={"name": " "}).status_code == 422
        assert client.patch(f"/api/food/items/{toast['id']}", json={"grams": -1}).status_code == 422

        # Adding a line the model missed takes the usual's numbers when the name matches.
        added = client.post(
            f"/api/food/meals/{meal['id']}/items", json={"name": "sourdough TOAST", "grams": 80}
        ).json()
        assert added["items"][2]["source"] == "usual"
        assert added["items"][2]["kcal"] == 240.0 and added["items"][2]["position"] == 2
        typed = client.post(
            f"/api/food/meals/{meal['id']}/items", json={"name": "Coffee", "kcal": 5}
        ).json()
        assert typed["items"][3]["source"] == "owner" and typed["kcal"] == 635.0

        removed = client.delete(f"/api/food/items/{typed['items'][3]['id']}").json()
        assert len(removed["items"]) == 3 and removed["kcal"] == 630.0
        assert client.delete(f"/api/food/items/{uuid.uuid4()}").status_code == 404

        # A later estimate snaps to the remembered usual. Retry is for a failed estimate.
        assert client.post(f"/api/food/meals/{meal['id']}/estimate").status_code == 409
        async with scoped_session(maker, OWNER) as s:
            await s.execute(
                text("UPDATE app.food_meals SET status = 'failed' WHERE id = :i"),
                {"i": meal["id"]},
            )
        await client_reestimate(client, meal["id"])
        await _run_estimates(
            maker,
            tmp_path,
            {
                "items": [
                    {
                        "name": "toast",
                        "grams": 10,
                        "kcal": 10,
                        "protein_g": 0,
                        "carbs_g": 0,
                        "fat_g": 0,
                        "usual": "Sourdough toast",
                    }
                ]
            },
        )
        snapped = client.get(f"/api/food/meals/{meal['id']}").json()
        assert [(i["name"], i["kcal"], i["source"]) for i in snapped["items"]] == [
            ("Sourdough toast", 120.0, "usual")
        ]

        # Until approved it is Needs review on Today, in no total, and its note is held.
        day = client.get("/api/food/day", params={"date": SHOWN, "tz_offset_minutes": -360}).json()
        assert day["meals"] == [] and day["totals"]["kcal"] == 0.0
        assert [m["id"] for m in day["needs_review"]] == [meal["id"]]
        assert day["needs_review"][0]["approved_at"] is None

        announced = (
            "SELECT count(*) FROM app.events WHERE type = 'note.created'"
            " AND payload->>'note_id' = :n"
        )
        assert await _count(maker, announced, n=meal["note_id"]) == 0
        approved = client.post(f"/api/food/meals/{meal['id']}/approve")
        assert approved.status_code == 200, approved.text
        assert approved.json()["approved_at"] is not None
        # Approval releases the note to ingest and announces it, once.
        assert client.post(f"/api/food/meals/{meal['id']}/approve").status_code == 200
        assert await _count(maker, announced, n=meal["note_id"]) == 1
        assert (
            await _count(
                maker,
                "SELECT count(*) FROM app.notes WHERE id = :n AND ingest_state = 'pending'",
                n=meal["note_id"],
            )
            == 1
        )
        assert client.get(f"/api/notes/{meal['note_id']}").status_code == 200

        # Today, on the owner's clock.
        day = client.get("/api/food/day", params={"date": SHOWN, "tz_offset_minutes": -360}).json()
        assert [m["id"] for m in day["meals"]] == [meal["id"]]
        assert day["totals"]["kcal"] == 120.0 and day["needs_review"] == []
        other = client.get(
            "/api/food/day", params={"date": SHOWN_NEXT, "tz_offset_minutes": -360}
        ).json()
        assert other["meals"] == [] and other["kcal_avg28"] == 120.0

        # Deleting the meal deletes its note, and the purge takes its rows.
        assert client.delete(f"/api/food/meals/{meal['id']}").status_code == 204
        assert client.get(f"/api/food/meals/{meal['id']}").status_code == 404
        assert client.get(f"/api/notes/{meal['note_id']}").status_code == 404
        assert (
            await _count(
                maker, "SELECT count(*) FROM app.food_items WHERE meal_id = :m", m=meal["id"]
            )
            == 0
        )
        # Removing the usual leaves no dangling line behind it.
        usual_id = client.get("/api/food/usuals").json()[0]["id"]
        assert client.delete(f"/api/food/usuals/{usual_id}").status_code == 204
        assert client.delete(f"/api/food/usuals/{usual_id}").status_code == 404
        assert client.get("/api/food/usuals").json() == []
    finally:
        client.__exit__(None, None, None)


def _jpeg_of(colour: str) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (16, 16), colour).save(buf, format="JPEG")
    return buf.getvalue()


async def test_a_meal_of_several_photos_sends_them_all(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        form = {
            "client_id": f"meal-{uuid.uuid4()}",
            "tz_offset_minutes": "-360",
            "eaten_at": f"{SHOWN}T12:15:00-06:00",
            "note": "the pasta and the label of the sauce",
        }
        colours = ["red", "green", "blue"]
        files = [("photo", (f"{c}.jpg", _jpeg_of(c), "image/jpeg")) for c in colours]
        created = client.post("/api/food/meals", data=form, files=files)
        assert created.status_code == 201, created.text
        meal = created.json()
        ids = meal["photo_attachment_ids"]
        assert len(ids) == 3 and ids[0] == meal["photo_attachment_id"]
        async with scoped_session(maker, OWNER) as s:
            names = (
                await s.execute(
                    text(
                        "SELECT a.id::text, a.filename FROM app.attachments a"
                        " WHERE a.note_id = :i ORDER BY a.created_at, a.id"
                    ),
                    {"i": meal["note_id"]},
                )
            ).all()
            expected = (
                await s.execute(
                    text("SELECT attachments_expected FROM app.notes WHERE id = :i"),
                    {"i": meal["note_id"]},
                )
            ).scalar_one()
        assert {n.id for n in names} == set(ids) and expected == 3
        by_id = {n.id: n.filename for n in names}
        assert by_id[ids[0]] == "red.jpg"

        # The outbox retrying it gets the same meal, with no second set of pictures.
        again = client.post("/api/food/meals", data=form, files=files).json()
        assert again["id"] == meal["id"] and sorted(again["photo_attachment_ids"]) == sorted(ids)

        fake = await _run_estimates(maker, tmp_path, ANSWER)
        assert len(fake.calls) == 1 and len(fake.calls[0]["images"]) == 3
        assert "3 photos of this one meal" in fake.calls[0]["user_text"]
        # A list read carries every picture too, not only the meal's own GET.
        day = client.get("/api/food/day", params={"date": SHOWN, "tz_offset_minutes": -360}).json()
        [listed] = [m for m in day["needs_review"] if m["id"] == meal["id"]]
        assert listed["photo_attachment_ids"] == ids

        too_many = [("photo", (f"{i}.jpg", _jpeg(), "image/jpeg")) for i in range(5)]
        refused = client.post(
            "/api/food/meals", data={**form, "client_id": f"m-{uuid.uuid4()}"}, files=too_many
        )
        assert refused.status_code == 422
    finally:
        client.__exit__(None, None, None)


async def test_a_photo_is_typed_by_its_bytes_and_held_to_its_caps(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        form = lambda: {"client_id": f"m-{uuid.uuid4()}"}  # noqa: E731
        # A PNG sent as a JPEG is stored as what it is.
        png = io.BytesIO()
        Image.new("RGB", (8, 8), "white").save(png, format="PNG")
        made = client.post(
            "/api/food/meals",
            data=form(),
            files={"photo": ("p.jpg", png.getvalue(), "image/jpeg")},
        )
        assert made.status_code == 201, made.text
        async with scoped_session(maker, OWNER) as s:
            stored = (
                await s.execute(
                    text("SELECT media_type FROM app.attachments WHERE id = :i"),
                    {"i": made.json()["photo_attachment_id"]},
                )
            ).scalar_one()
        assert stored == "image/png"
        # A page that says it is a JPEG is refused for what its bytes are.
        fake = client.post(
            "/api/food/meals",
            data=form(),
            files={"photo": ("p.jpg", b"<html><script>x</script>", "image/jpeg")},
        )
        assert fake.status_code == 415
        # Nothing the estimate can't read gets in: a HEIC (no HEIF plugin, no vision API takes
        # it) or a GIF is said so on the phone.
        for head in (b"\0\0\0\x18ftypheic\0\0\0\0", b"GIF89a" + b"\0" * 10):
            odd = client.post(
                "/api/food/meals",
                data=form(),
                files={"photo": ("p.heic", head + b"\0" * 64, "image/jpeg")},
            )
            assert odd.status_code == 415 and "JPEG, PNG or WebP" in odd.json()["detail"]
        # A photo part with no filename parses as text: refused, not silently dropped.
        textual = client.post(
            "/api/food/meals", data={**form(), "photo": "not a file", "note": "toast"}
        )
        assert textual.status_code == 422 and textual.json()["detail"] == "photo must be a file"

        # Every picture is checked before any is stored: a good one beside a bad one leaves
        # no blob behind.
        def blob_files() -> set[Path]:
            return {f for f in tmp_path.rglob("*") if f.is_file()}

        before = blob_files()
        good = b"\xff\xd8\xff" + uuid.uuid4().bytes * 8
        mixed = [
            ("photo", ("a.jpg", good, "image/jpeg")),
            ("photo", ("b.gif", b"GIF89a" + b"\0" * 64, "image/jpeg")),
        ]
        assert client.post("/api/food/meals", data=form(), files=mixed).status_code == 415
        assert blob_files() == before

        monkeypatch.setattr(food_api, "FOOD_PHOTO_MAX_BYTES", 1024)
        big = client.post(
            "/api/food/meals",
            data=form(),
            files={"photo": ("p.jpg", b"\xff\xd8\xff" + b"\0" * 4096, "image/jpeg")},
        )
        assert big.status_code == 413
        monkeypatch.setattr(food_api, "FOOD_PHOTO_MAX_BYTES", 10 * 1024)
        # The meal's own budget: three pictures each under the per-photo cap, over it together.
        monkeypatch.setattr(food_api, "FOOD_UPLOAD_MAX_BYTES", 8 * 1024)
        many = [
            ("photo", (f"{i}.jpg", b"\xff\xd8\xff" + b"\0" * 3000, "image/jpeg")) for i in range(3)
        ]
        assert client.post("/api/food/meals", data=form(), files=many).status_code == 413
        assert blob_files() == before
        # A declared length past the cap is refused before the body is read.
        monkeypatch.setattr(food_api, "FOOD_UPLOAD_MAX_BYTES", 0)
        monkeypatch.setattr(food_api, "_FORM_SLACK", 100)
        huge = client.post(
            "/api/food/meals",
            data=form(),
            files={"photo": ("p.jpg", b"\xff\xd8\xff" + b"\0" * 500, "image/jpeg")},
        )
        assert huge.status_code == 413 and huge.json()["detail"] == "photos too large"
    finally:
        client.__exit__(None, None, None)


class _SlowNotes(SqlNotesRepo):
    """Each picture's attach takes a while, so a second capture can start in between."""

    async def add_attachment(self, ctx, **kw):  # type: ignore[override]  # noqa: ANN001, ANN003, ANN201
        await asyncio.sleep(0.2)
        return await super().add_attachment(ctx, **kw)


class _Jobs:
    def __init__(self) -> None:
        self.kinds: list[str] = []

    async def enqueue(self, ctx, kind, payload, **kw):  # noqa: ANN001, ANN003, ANN201
        self.kinds.append(kind)


async def test_two_captures_of_one_client_id_leave_one_set_of_pictures(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
) -> None:
    from jbrain.food import capture
    from jbrain.food.capture import StoredPhoto

    food, jobs = FoodRepo(maker), _Jobs()
    photos = [StoredPhoto(f"{i}" * 64, f"{i}.jpg", "image/jpeg", 1) for i in range(1, 4)]
    client_id = f"twin-{uuid.uuid4()}"

    async def one(notes: SqlNotesRepo, after: float) -> str:
        await asyncio.sleep(after)
        meal = await capture.capture_meal(
            notes,
            food,
            jobs,  # type: ignore[arg-type]
            OWNER,
            principal_id=OWNER.principal_id,
            client_id=client_id,
            text=None,
            photos=photos,
            eaten_at=datetime.now(UTC) - timedelta(hours=1),
            tz_offset_minutes=0,
        )
        return meal.id

    # The retry starts once the first has attached one picture: unlocked, it attached its own
    # two and made the meal, and the first kept all three of its own. Locked, it is turned
    # away at once, holding no connection while it waits; sent again later, it finds the meal.
    first, second = await asyncio.gather(
        one(_SlowNotes(maker), 0), one(SqlNotesRepo(maker), 0.3), return_exceptions=True
    )
    assert isinstance(second, capture.CaptureBusy), second
    assert isinstance(first, str)
    assert await one(SqlNotesRepo(maker), 0) == first
    async with scoped_session(maker, OWNER) as s:
        n = (
            await s.execute(
                text(
                    "SELECT count(*) FROM app.attachments a JOIN app.food_meals m"
                    " ON m.source_note_id = a.note_id WHERE m.id = :m"
                ),
                {"m": first},
            )
        ).scalar_one()
    assert n == 3
    assert jobs.kinds.count("food_estimate") == 1


async def test_a_busy_capture_is_a_409_to_try_again(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jbrain.food import capture

    async def busy(*_a, **_k):  # noqa: ANN002, ANN003, ANN202
        raise capture.CaptureBusy("this meal is still being saved")

    client = await _client(database_url, maker, tmp_path)
    try:
        monkeypatch.setattr(capture, "capture_meal", busy)
        out = client.post("/api/food/meals", data={"client_id": "c-busy", "note": "toast"})
        assert out.status_code == 409
        # The header is what tells the phone this 409 is "again shortly", not "gone".
        assert out.headers["retry-after"] == food_api.CAPTURE_RETRY_AFTER
    finally:
        client.__exit__(None, None, None)


async def client_reestimate(client: TestClient, meal_id: str) -> None:
    out = client.post(f"/api/food/meals/{meal_id}/estimate")
    assert out.status_code == 200 and out.json()["status"] == "estimating"


async def test_note_only_meal_and_a_failed_estimate(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        assert (
            client.post("/api/food/meals", data={"client_id": f"m-{uuid.uuid4()}"}).status_code
            == 422
        )
        bad = client.post(
            "/api/food/meals",
            data={"client_id": f"m-{uuid.uuid4()}"},
            files={"photo": ("x.txt", b"hello", "text/plain")},
        )
        assert bad.status_code == 415
        meal = client.post(
            "/api/food/meals",
            data={
                "client_id": f"m-{uuid.uuid4()}",
                "note": " 2 eggs and toast ",
                "eaten_at": f"{SHOWN}T19:00:00",
            },
        ).json()
        assert meal["note_text"] == "2 eggs and toast" and meal["photo_attachment_id"] is None
        assert meal["meal_label"] == "dinner"
        fake = await _run_estimates(maker, tmp_path, "the model rambled")
        assert fake.calls[0]["images"] == []
        failed = client.get(f"/api/food/meals/{meal['id']}").json()
        assert failed["status"] == "failed" and failed["items"] == []
        assert client.post(f"/api/food/meals/{uuid.uuid4()}/estimate").status_code == 404
        assert client.get("/api/food/meals/not-a-uuid").status_code == 404
        assert (
            client.post("/api/food/meals/not-a-uuid/items", json={"name": "x"}).status_code == 404
        )
    finally:
        client.__exit__(None, None, None)


async def test_weight_round_trip(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        now = datetime.now(UTC).replace(microsecond=0)
        cid = f"w-{uuid.uuid4()}"
        first = client.post(
            "/api/food/weight",
            json={
                "client_id": cid,
                "value": 183.4,
                "unit": "lb",
                "measured_at": (now - timedelta(days=2)).isoformat(),
            },
        )
        assert first.status_code == 201, first.text
        entry = first.json()
        assert entry["value"] == 183.4 and entry["unit"] == "lb"
        note = client.get(f"/api/notes/{entry['note_id']}").json()
        assert note["body"] == "Weight 183.4 lb" and note["destination"] == "Weight"
        retry = client.post(
            "/api/food/weight", json={"client_id": cid, "value": 183.4, "unit": "lb"}
        )
        assert retry.json()["id"] == entry["id"]
        second = client.post(
            "/api/food/weight",
            json={
                "client_id": f"w-{uuid.uuid4()}",
                "value": 182.6,
                "unit": "lb",
                "measured_at": now.isoformat(),
            },
        ).json()
        assert (
            client.post(
                "/api/food/weight", json={"client_id": "x", "value": 5, "unit": "lb"}
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/food/weight", json={"client_id": "x", "value": 80, "unit": "stone"}
            ).status_code
            == 422
        )

        series = client.get("/api/food/weight", params={"days": 7}).json()
        assert [w["id"] for w in series] == [entry["id"], second["id"]]
        day = client.get(
            "/api/food/day", params={"date": now.date().isoformat(), "tz_offset_minutes": 0}
        ).json()
        assert day["weight"]["id"] == second["id"]
        assert day["weight_avg7"] == 183.0
        assert day["last_weight"]["id"] == second["id"]
        assert day["kcal_avg28"] is None
        assert day["weight_latest"]["id"] == second["id"]
        # A later day without a weigh-in shows the newest before it; an earlier one, none of
        # these, though the newest of all is still there for the sheet.
        later = client.get(
            "/api/food/day",
            params={"date": (now + timedelta(days=3)).date().isoformat(), "tz_offset_minutes": 0},
        ).json()
        assert later["weight"] is None and later["weight_latest"]["id"] == second["id"]
        earlier = client.get(
            "/api/food/day",
            params={"date": (now - timedelta(days=3)).date().isoformat(), "tz_offset_minutes": 0},
        ).json()
        assert earlier["weight_latest"] is None and earlier["last_weight"]["id"] == second["id"]

        assert client.delete(f"/api/food/weight/{second['id']}").status_code == 204
        assert client.delete(f"/api/food/weight/{second['id']}").status_code == 404
        assert client.delete("/api/food/weight/nope").status_code == 404
        assert [w["id"] for w in client.get("/api/food/weight").json()] == [entry["id"]]
    finally:
        client.__exit__(None, None, None)


async def _seed_meal_and_weight(maker: async_sessionmaker) -> dict[str, str]:
    ids = {k: str(uuid.uuid4()) for k in ("meal_note", "weight_note", "meal", "item", "weight")}
    async with scoped_session(maker, OWNER) as s:
        for key in ("meal_note", "weight_note"):
            await s.execute(
                text(
                    "INSERT INTO app.notes (id, client_id, domain_code, body)"
                    " VALUES (:id, :cid, 'general', 'x')"
                ),
                {"id": ids[key], "cid": str(uuid.uuid4())},
            )
        await s.execute(
            text(
                "INSERT INTO app.food_meals (id, source_note_id, eaten_at, meal_label)"
                " VALUES (:id, :nid, now(), 'lunch')"
            ),
            {"id": ids["meal"], "nid": ids["meal_note"]},
        )
        await s.execute(
            text(
                "INSERT INTO app.food_items (id, meal_id, name, source)"
                " VALUES (:id, :mid, 'soup', 'model')"
            ),
            {"id": ids["item"], "mid": ids["meal"]},
        )
        await s.execute(
            text(
                "INSERT INTO app.weight_entries (id, source_note_id, measured_at, value, unit)"
                " VALUES (:id, :nid, now(), 80, 'kg')"
            ),
            {"id": ids["weight"], "nid": ids["weight_note"]},
        )
    return ids


async def test_rebuild_purge_keeps_rows_and_privacy_purge_removes_them(
    maker: async_sessionmaker,
) -> None:
    ids = await _seed_meal_and_weight(maker)
    for note in ("meal_note", "weight_note"):
        async with scoped_session(maker, OWNER) as s:
            await purge_note_artifacts(s, uuid.UUID(ids[note]), keep_pinned=True)
    assert await _count(maker, "SELECT count(*) FROM app.food_meals WHERE id = :i", i=ids["meal"])
    assert await _count(
        maker, "SELECT count(*) FROM app.weight_entries WHERE id = :i", i=ids["weight"]
    )
    for note in ("meal_note", "weight_note"):
        async with scoped_session(maker, OWNER) as s:
            await purge_note_artifacts(s, uuid.UUID(ids[note]))
    for table, key in (
        ("food_meals", "meal"),
        ("food_items", "item"),
        ("weight_entries", "weight"),
    ):
        assert (
            await _count(maker, f"SELECT count(*) FROM app.{table} WHERE id = :i", i=ids[key]) == 0
        )


async def test_domain_move_carries_the_tracker_rows(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    tmp_path: Path,
) -> None:
    ids = await _seed_meal_and_weight(maker)
    client = await _client(database_url, maker, tmp_path)
    try:
        for note in ("meal_note", "weight_note"):
            moved = client.patch(f"/api/notes/{ids[note]}", json={"domain": "health"})
            assert moved.status_code == 200, moved.text
    finally:
        client.__exit__(None, None, None)
    for table, key in (
        ("food_meals", "meal"),
        ("food_items", "item"),
        ("weight_entries", "weight"),
    ):
        assert (
            await _count(
                maker,
                f"SELECT count(*) FROM app.{table} WHERE id = :i AND domain_code = 'health'",
                i=ids[key],
            )
            == 1
        )
    # The general-narrowed estimate can no longer see it, so it must not wait on one.
    assert (
        await _count(
            maker,
            "SELECT count(*) FROM app.food_meals WHERE id = :i AND status = 'failed'",
            i=ids["meal"],
        )
        == 1
    )


async def test_replaying_a_deleted_capture_is_refused_and_leaves_no_row(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        form = {"client_id": f"replay-{uuid.uuid4()}", "note": "soup"}
        meal = client.post("/api/food/meals", data=form).json()
        assert client.delete(f"/api/food/meals/{meal['id']}").status_code == 204
        replay = client.post("/api/food/meals", data=form)
        assert replay.status_code == 409
        assert (
            await _count(
                maker,
                "SELECT count(*) FROM app.food_meals WHERE source_note_id = :n",
                n=meal["note_id"],
            )
            == 0
        )

        weight = {"client_id": f"replay-{uuid.uuid4()}", "value": 80, "unit": "kg"}
        entry = client.post("/api/food/weight", json=weight).json()
        assert client.delete(f"/api/food/weight/{entry['id']}").status_code == 204
        assert client.post("/api/food/weight", json=weight).status_code == 409
        assert (
            await _count(
                maker,
                "SELECT count(*) FROM app.weight_entries WHERE source_note_id = :n",
                n=entry["note_id"],
            )
            == 0
        )
    finally:
        client.__exit__(None, None, None)


async def test_cancel_by_client_id_after_the_meal_landed(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        form = {"client_id": f"cancel-{uuid.uuid4()}", "note": "soup"}
        meal = client.post("/api/food/meals", data=form).json()
        cancel = f"/api/food/meals/by-client/{form['client_id']}"
        assert client.delete(cancel).status_code == 204
        assert client.get(f"/api/food/meals/{meal['id']}").status_code == 404
        assert (
            await _count(
                maker,
                "SELECT count(*) FROM app.notes WHERE id = :n AND deleted_at IS NOT NULL",
                n=meal["note_id"],
            )
            == 1
        )
        assert (
            await _count(
                maker,
                "SELECT count(*) FROM app.food_meals WHERE source_note_id = :n",
                n=meal["note_id"],
            )
            == 0
        )
        assert client.post("/api/food/meals", data=form).status_code == 409
        assert client.delete(cancel).status_code == 204
    finally:
        client.__exit__(None, None, None)


async def test_cancel_by_client_id_before_the_meal_landed_refuses_the_late_post(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        form = {"client_id": f"cancel-{uuid.uuid4()}", "note": "soup"}
        cancel = f"/api/food/meals/by-client/{form['client_id']}"
        assert client.delete(cancel).status_code == 204
        assert client.delete(cancel).status_code == 204
        assert client.post("/api/food/meals", data=form).status_code == 409
        assert (
            await _count(
                maker,
                "SELECT count(*) FROM app.food_meals m JOIN app.notes n"
                " ON n.id = m.source_note_id WHERE n.client_id = :c",
                c=form["client_id"],
            )
            == 0
        )
    finally:
        client.__exit__(None, None, None)


async def test_cancel_by_client_id_never_deletes_a_capture_that_is_not_a_meal(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        weight = {"client_id": f"cancel-{uuid.uuid4()}", "value": 80, "unit": "kg"}
        entry = client.post("/api/food/weight", json=weight).json()
        cancel = client.delete(f"/api/food/meals/by-client/{weight['client_id']}")
        assert cancel.status_code == 409
        assert entry["id"] in [w["id"] for w in client.get("/api/food/weight").json()]
    finally:
        client.__exit__(None, None, None)


async def test_a_meal_never_lands_on_a_note_deleted_after_its_insert(
    maker: async_sessionmaker,
) -> None:
    """The cancel can delete the note between a capture's note insert and its meal
    insert; the meal insert must then refuse rather than hang rows on a purged note."""
    notes = SqlNotesRepo(maker)
    info, _ = await notes.create_note(
        OWNER, client_id=f"race-{uuid.uuid4()}", domain="general", destination="Food", body="x"
    )
    assert await notes.delete_note(OWNER, info.id)
    with pytest.raises(FoodConflict):
        await FoodRepo(maker).create_meal(
            OWNER,
            note_id=info.id,
            domain="general",
            photo_attachment_id=None,
            eaten_at=datetime.now(UTC),
            tz_offset_minutes=0,
            note_text="x",
        )


async def test_the_tombstone_is_born_deleted_and_yields_to_a_landed_capture(
    maker: async_sessionmaker,
) -> None:
    repo = FoodRepo(maker)
    cid = f"tomb-{uuid.uuid4()}"
    claim = {"client_id": cid, "domain": "general", "destination": "Food", "body": "x"}
    assert await repo.tombstone(OWNER, **claim)
    capture = await repo.capture(OWNER, cid)
    assert capture is not None and capture.deleted and not capture.has_meal
    assert not await repo.tombstone(OWNER, **claim)


async def test_cancel_deletes_a_capture_that_lands_between_its_lookup_and_tombstone(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The POST's note can land after the cancel looked and found nothing; the tombstone
    then collides on the client_id, and the cancel must delete what landed instead."""
    client = await _client(database_url, maker, tmp_path)
    try:
        form = {"client_id": f"cancel-{uuid.uuid4()}", "note": "soup"}
        meal = client.post("/api/food/meals", data=form).json()
        real = FoodRepo.capture
        looks: list[str] = []

        async def blind_first(self: FoodRepo, ctx: Any, client_id: str) -> Any:
            looks.append(client_id)
            return None if len(looks) == 1 else await real(self, ctx, client_id)

        monkeypatch.setattr(FoodRepo, "capture", blind_first)
        assert client.delete(f"/api/food/meals/by-client/{form['client_id']}").status_code == 204
        assert len(looks) == 2
        assert client.get(f"/api/food/meals/{meal['id']}").status_code == 404
        assert (
            await _count(
                maker,
                "SELECT count(*) FROM app.notes WHERE client_id = :c AND deleted_at IS NOT NULL",
                c=form["client_id"],
            )
            == 1
        )
    finally:
        client.__exit__(None, None, None)


async def test_a_twin_whose_meal_was_purged_before_its_read_is_refused(
    maker: async_sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    notes = SqlNotesRepo(maker)
    info, _ = await notes.create_note(
        OWNER, client_id=f"twin-{uuid.uuid4()}", domain="general", destination="Food", body="x"
    )

    class _Dup(Exception):
        sqlstate = "23505"

        def __str__(self) -> str:
            return 'duplicate key value violates "food_meals_source_note_id_key"'

    async def collide(self: FoodRepo, ctx: Any, meal: Any) -> Any:
        raise IntegrityError("INSERT", {}, _Dup())

    monkeypatch.setattr(FoodRepo, "_insert_meal", collide)
    with pytest.raises(FoodConflict):
        await FoodRepo(maker).create_meal(
            OWNER,
            note_id=info.id,
            domain="general",
            photo_attachment_id=None,
            eaten_at=datetime.now(UTC),
            tz_offset_minutes=0,
            note_text="x",
        )


async def test_a_cancel_waits_for_the_meal_insert_then_purges_its_rows(
    maker: async_sessionmaker,
) -> None:
    """The meal insert holds its note's row lock; a cancel's note delete queues behind it
    and, once the insert commits, purges the meal it would otherwise have missed."""
    notes = SqlNotesRepo(maker)
    info, _ = await notes.create_note(
        OWNER, client_id=f"order-{uuid.uuid4()}", domain="general", destination="Food", body="x"
    )
    async with scoped_session(maker, OWNER) as s:
        await s.execute(text("SELECT id FROM app.notes WHERE id = :n FOR UPDATE"), {"n": info.id})
        cancel = asyncio.create_task(notes.delete_note(OWNER, info.id))
        await asyncio.sleep(0.5)
        assert not cancel.done()
        await s.execute(
            text(
                "INSERT INTO app.food_meals (source_note_id, eaten_at, meal_label)"
                " VALUES (:n, now(), 'lunch')"
            ),
            {"n": info.id},
        )
    assert await asyncio.wait_for(cancel, timeout=10)
    assert (
        await _count(
            maker, "SELECT count(*) FROM app.food_meals WHERE source_note_id = :n", n=info.id
        )
        == 0
    )


async def test_backfill_sweeps_a_deleted_notes_tracker_rows(maker: async_sessionmaker) -> None:
    ids = await _seed_meal_and_weight(maker)
    async with scoped_session(maker, OWNER) as s:
        await s.execute(
            text("UPDATE app.notes SET deleted_at = now() WHERE id IN (:a, :b)"),
            {"a": ids["meal_note"], "b": ids["weight_note"]},
        )
    assert await backfill_deleted_note_artifacts(maker) >= 2
    for table, key in (("food_meals", "meal"), ("weight_entries", "weight")):
        assert (
            await _count(maker, f"SELECT count(*) FROM app.{table} WHERE id = :i", i=ids[key]) == 0
        )


async def test_a_second_meal_row_for_one_note_returns_the_first(
    maker: async_sessionmaker,
) -> None:
    """Two identical captures racing past create_note both reach the meal insert; the
    loser must get the winner's meal back, not a 500 off the unique key."""
    ids = await _seed_meal_and_weight(maker)
    repo = FoodRepo(maker)
    meal, created = await repo.create_meal(
        OWNER,
        note_id=ids["meal_note"],
        domain="general",
        photo_attachment_id=None,
        eaten_at=datetime.now(UTC),
        tz_offset_minutes=0,
        note_text="soup",
    )
    assert meal.id == ids["meal"] and not created
    entry, created = await repo.create_weight(
        OWNER,
        note_id=ids["weight_note"],
        domain="general",
        measured_at=datetime.now(UTC),
        value=81,
        unit="kg",
    )
    assert entry.id == ids["weight"] and not created


async def test_reestimate_is_refused_for_a_ready_or_moved_meal(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        meal = client.post(
            "/api/food/meals", data={"client_id": f"r-{uuid.uuid4()}", "note": "an apple"}
        ).json()
        # Still estimating (a stuck job) may be retried.
        assert client.post(f"/api/food/meals/{meal['id']}/estimate").status_code == 200
        await _run_estimates(maker, tmp_path, ANSWER)
        assert client.post(f"/api/food/meals/{meal['id']}/estimate").status_code == 409

        # Held until logged, the note is out of the notes routes; logged, it can be moved.
        held = client.patch(f"/api/notes/{meal['note_id']}", json={"domain": "health"})
        assert held.status_code == 404
        assert client.post(f"/api/food/meals/{meal['id']}/approve").status_code == 200
        moved = client.patch(f"/api/notes/{meal['note_id']}", json={"domain": "health"})
        assert moved.status_code == 200
        async with scoped_session(maker, OWNER) as s:
            await s.execute(
                text("UPDATE app.food_meals SET status = 'failed' WHERE id = :i"),
                {"i": meal["id"]},
            )
        refused = client.post(f"/api/food/meals/{meal['id']}/estimate")
        assert refused.status_code == 409
        assert client.get(f"/api/food/meals/{meal['id']}").json()["status"] == "failed"

        # A meal moved out of the log neither reads nor writes the owner's (general) usuals.
        item = client.get(f"/api/food/meals/{meal['id']}").json()["items"][0]
        remember = client.patch(f"/api/food/items/{item['id']}", json={"remember": True})
        assert remember.status_code == 409
        client.patch(
            f"/api/food/items/{item['id']}", json={"name": "fried eggs"}
        )  # an ordinary fix still works
        async with scoped_session(maker, OWNER) as s:
            await s.execute(
                text(
                    "INSERT INTO app.food_usuals (name, grams, kcal) VALUES ('Banana', 120, 105)"
                    " ON CONFLICT DO NOTHING"
                )
            )
        added = client.post(
            f"/api/food/meals/{meal['id']}/items", json={"name": "banana", "kcal": 90}
        ).json()
        assert added["items"][-1]["source"] == "owner" and added["items"][-1]["kcal"] == 90.0
        assert (
            await _count(
                maker, "SELECT count(*) FROM app.food_usuals WHERE domain_code <> 'general'"
            )
            == 0
        )
    finally:
        client.__exit__(None, None, None)


class _RacingRepo(FoodRepo):
    """Lets a twin of the capture insert its meal (with its own copy of the photo) or its
    weigh-in in the gap between this request's note and its row — the race the routes
    must lose gracefully."""

    async def create_meal(self, ctx, *, note_id, domain, photo_attachment_id, **kw):  # type: ignore[override]  # noqa: ANN001, ANN003, ANN201
        twin = await SqlNotesRepo(self._maker).add_attachment(
            ctx,
            note_id=note_id,
            sha256="0" * 64,
            filename="twin.jpg",
            media_type="image/jpeg",
            size_bytes=1,
        )
        assert twin is not None
        await super().create_meal(
            ctx, note_id=note_id, domain=domain, photo_attachment_id=twin.id, **kw
        )
        return await super().create_meal(
            ctx, note_id=note_id, domain=domain, photo_attachment_id=photo_attachment_id, **kw
        )

    async def create_weight(self, ctx, **kw):  # type: ignore[override]  # noqa: ANN001, ANN003, ANN201
        await super().create_weight(ctx, **kw)
        return await super().create_weight(ctx, **kw)


async def test_the_creator_losing_the_row_race_drops_its_photo_and_announces_nothing(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    client.app.dependency_overrides[food_api.get_food_repo] = (  # type: ignore[attr-defined]
        lambda maker=Depends(get_session_maker): _RacingRepo(maker)  # noqa: B008
    )
    try:
        out = client.post(
            "/api/food/meals",
            data={"client_id": f"race-{uuid.uuid4()}"},
            files={"photo": ("plate.jpg", _jpeg(), "image/jpeg")},
        )
        assert out.status_code == 201, out.text
        meal = out.json()
        async with scoped_session(maker, OWNER) as s:
            left = (
                await s.execute(
                    text("SELECT id::text, filename FROM app.attachments WHERE note_id = :n"),
                    {"n": meal["note_id"]},
                )
            ).all()
        # Only the winner's photo is left on the note, and it is the meal's.
        assert [(a.id, a.filename) for a in left] == [(meal["photo_attachment_id"], "twin.jpg")]
        # The note is held until approval, so neither request announces it.
        assert (
            await _count(
                maker,
                "SELECT count(*) FROM app.events WHERE type = 'note.created'"
                " AND payload->>'note_id' = :n",
                n=meal["note_id"],
            )
            == 0
        )
        assert (
            await _count(
                maker,
                "SELECT count(*) FROM app.jobs WHERE kind = 'food_estimate'"
                " AND payload->>'meal_id' = :m",
                m=meal["id"],
            )
            == 0
        )
        # The dropped copy's re-ingest is still queued (the handler skips it while held),
        # so a meal logged in the meantime is indexed without the second photo.
        assert (
            await _count(
                maker,
                "SELECT count(*) FROM app.jobs WHERE kind = 'ingest_note'"
                " AND payload->>'note_id' = :n",
                n=meal["note_id"],
            )
            == 1
        )

        weight = client.post(
            "/api/food/weight",
            json={"client_id": f"race-{uuid.uuid4()}", "value": 80, "unit": "kg"},
        )
        assert weight.status_code == 201, weight.text
        assert (
            await _count(
                maker,
                "SELECT count(*) FROM app.events WHERE type = 'note.created'"
                " AND payload->>'note_id' = :n",
                n=weight.json()["note_id"],
            )
            == 1
        )
    finally:
        client.app.dependency_overrides.clear()  # type: ignore[attr-defined]
        client.__exit__(None, None, None)


async def test_a_late_estimate_job_changes_nothing(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        meal = client.post(
            "/api/food/meals", data={"client_id": f"late-{uuid.uuid4()}", "note": "eggs"}
        ).json()
        await _run_estimates(maker, tmp_path, ANSWER)
        item = client.get(f"/api/food/meals/{meal['id']}").json()["items"][0]
        edited = client.patch(f"/api/food/items/{item['id']}", json={"grams": 50}).json()
        # A duplicate job arriving after the estimate (and the owner's fix) is a no-op,
        # whether its model call succeeds or fails.
        model_calls.configure(maker, source="worker")
        for answer in (json.dumps({"items": []}), "garbage"):
            fake = FakeLlmClient([answer])
            router = LlmRouter({"local": fake}, {MEAL_TASK: ("local", "test-vision")})
            await FoodEstimator(maker, FsBlobStore(tmp_path), router).estimate(
                {"meal_id": meal["id"]}, HEALTH_ONLY
            )
        model_calls.reset()
        assert client.get(f"/api/food/meals/{meal['id']}").json() == edited
    finally:
        client.__exit__(None, None, None)
