"""The after photo end to end against real Postgres, the vision call faked (FOOD_TRACKER_PLAN.md
F9): a counted meal takes a picture of what was left, the leftovers pass scales each line to
what was eaten while keeping what was served, a logged meal stays on the day throughout, and
removing the photo counts the plate whole again."""

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain import model_calls, queue
from jbrain.db.session import scoped_session
from jbrain.food.estimate import MEAL_TASK
from jbrain.food.leftovers import FOOD_LEFTOVERS_KIND, FoodLeftovers
from jbrain.food.repo import FoodRepo
from jbrain.llm import FakeLlmClient, LlmRouter
from jbrain.storage import FsBlobStore
from jbrain.worker import resolve_exec_context
from tests.conftest import docker_available
from tests.integration.test_food_api_pg import (
    ANSWER,
    SHOWN,
    _client,
    _count,
    _jpeg,
    _jpeg_of,
    _run_estimates,
    maker,  # noqa: F401
)
from tests.integration.test_rls import OWNER, database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

HALF_THE_EGGS = {
    "lines": [{"line": 1, "left": 0.5}, {"line": 2, "left": 0}],
    "summary": "About half the eggs left.",
}


async def _run_leftovers(
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
    answer: dict[str, Any] | str,
) -> FakeLlmClient:
    """Every queued leftovers job, run as the worker would, under the job's narrowed scope."""
    fake = FakeLlmClient([answer if isinstance(answer, str) else json.dumps(answer)])
    router = LlmRouter({"local": fake}, {MEAL_TASK: ("local", "test-vision")})
    job_impl = FoodLeftovers(maker, FsBlobStore(tmp_path), router)
    model_calls.configure(maker, source="worker")
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        rows = (
            await s.execute(
                text(
                    "UPDATE app.jobs SET status = 'done' WHERE kind = :kind"
                    " AND status = 'queued' RETURNING id, payload, principal_id, domain_code"
                ),
                {"kind": FOOD_LEFTOVERS_KIND},
            )
        ).all()
    for row in rows:
        job = queue.Job(
            id=str(row.id),
            kind=FOOD_LEFTOVERS_KIND,
            payload=row.payload,
            attempts=0,
            max_attempts=1,
            principal_id=str(row.principal_id) if row.principal_id else None,
            domain_code=row.domain_code,
        )
        ctx = resolve_exec_context(job)
        assert ctx.owner_scoped and tuple(ctx.domain_scopes) == ("general",)
        await job_impl.run(job.payload, ctx)
    model_calls.reset()
    return fake


def _new_meal(client: TestClient) -> dict[str, Any]:
    form = {
        "client_id": f"meal-{uuid.uuid4()}",
        "tz_offset_minutes": "-360",
        "eaten_at": f"{SHOWN}T08:15:00-06:00",
    }
    created = client.post(
        "/api/food/meals", data=form, files={"photo": ("plate.jpg", _jpeg(), "image/jpeg")}
    )
    assert created.status_code == 201, created.text
    return created.json()


def _after(client: TestClient, meal_id: str, colour: str = "gray") -> Any:
    return client.post(
        f"/api/food/meals/{meal_id}/after",
        files={"photo": ("after.jpg", _jpeg_of(colour), "image/jpeg")},
    )


def _day(client: TestClient) -> dict[str, Any]:
    return client.get("/api/food/day", params={"date": SHOWN, "tz_offset_minutes": -360}).json()


async def _attachments(maker: async_sessionmaker, note_id: str) -> int:  # noqa: F811
    return await _count(maker, "SELECT count(*) FROM app.attachments WHERE note_id = :n", n=note_id)


async def test_an_after_photo_counts_only_what_was_eaten(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        meal = _new_meal(client)
        # Nothing to judge yet: refused before the photo is stored or attached.
        early = _after(client, meal["id"])
        assert early.status_code == 409
        assert await _attachments(maker, meal["note_id"]) == 1

        await _run_estimates(maker, tmp_path, ANSWER)
        assert client.post(f"/api/food/meals/{meal['id']}/approve").status_code == 200
        assert _day(client)["totals"]["kcal"] == 290.0

        added = _after(client, meal["id"])
        assert added.status_code == 200, added.text
        waiting = added.json()
        after_id = waiting["after_photo_attachment_id"]
        assert after_id is not None and waiting["leftovers_status"] == "estimating"
        # The after picture is never one of the meal's own, so a recount never eats it.
        assert after_id not in waiting["photo_attachment_ids"]
        assert waiting["photo_attachment_ids"] == [meal["photo_attachment_id"]]
        # A logged meal stays counted, whole, while the pass runs.
        assert _day(client)["totals"]["kcal"] == 290.0
        reingest = (
            "SELECT count(*) FROM app.jobs WHERE kind = 'ingest_note' AND payload->>'note_id' = :n"
        )
        assert await _count(maker, reingest, n=meal["note_id"]) >= 1

        fake = await _run_leftovers(maker, tmp_path, HALF_THE_EGGS)
        [call] = fake.calls
        assert len(call["images"]) == 2
        assert "LAST photo" in call["user_text"]
        assert "1. fried eggs: 100 g served, 180 kcal" in call["user_text"]

        done = client.get(f"/api/food/meals/{meal['id']}").json()
        assert done["leftovers_status"] == "ready"
        assert done["leftovers_note"] == "About half the eggs left."
        eggs, toast = done["items"]
        assert (eggs["grams"], eggs["kcal"]) == (50.0, 90.0)
        assert (eggs["served_grams"], eggs["served_kcal"], eggs["left_share"]) == (100, 180, 0.5)
        # Eaten whole: counted as served, with nothing kept beside it.
        assert toast["kcal"] == 110.0 and toast["left_share"] is None
        assert done["kcal"] == 200.0
        assert _day(client)["totals"]["kcal"] == 200.0

        # A second after photo replaces the first, judged from the plate as served.
        again = _after(client, meal["id"], "black")
        assert again.status_code == 200
        second_id = again.json()["after_photo_attachment_id"]
        assert second_id != after_id
        assert await _attachments(maker, meal["note_id"]) == 2
        fake = await _run_leftovers(
            maker, tmp_path, {"lines": [{"line": 1, "left": 0.25}], "summary": "a bit left"}
        )
        assert "1. fried eggs: 100 g served, 180 kcal" in fake.calls[0]["user_text"]
        eggs = client.get(f"/api/food/meals/{meal['id']}").json()["items"][0]
        assert (eggs["grams"], eggs["kcal"], eggs["left_share"]) == (75.0, 135.0, 0.25)

        # The owner's own fix is what they ate: the share left follows it, what was served
        # stays, and eating it all is a line eaten whole.
        fixed = client.patch(f"/api/food/items/{eggs['id']}", json={"grams": 60}).json()
        assert fixed["items"][0]["kcal"] == 108.0
        assert (fixed["items"][0]["left_share"], fixed["items"][0]["served_grams"]) == (0.4, 100)
        # A Retake judges the plate as served again, never the owner's eaten line.
        _after(client, meal["id"], "navy")
        fake = await _run_leftovers(maker, tmp_path, {"lines": [], "summary": "clean plate"})
        assert "1. fried eggs: 100 g served, 180 kcal" in fake.calls[0]["user_text"]
        # A line the answer skipped counts whole, not as the last photo scaled it.
        assert client.get(f"/api/food/meals/{meal['id']}").json()["kcal"] == 290.0
        # A line judged all left, then fixed: counted at the plate's density, and eating more
        # than was served is a line eaten whole.
        _after(client, meal["id"], "olive")
        await _run_leftovers(maker, tmp_path, {"lines": [{"line": 1, "left": 1}], "summary": ""})
        gone = client.get(f"/api/food/meals/{meal['id']}").json()["items"][0]
        assert (gone["kcal"], gone["left_share"]) == (0.0, 1.0)
        half = client.patch(f"/api/food/items/{eggs['id']}", json={"grams": 50}).json()
        assert (half["items"][0]["kcal"], half["items"][0]["left_share"]) == (90.0, 0.5)
        whole = client.patch(f"/api/food/items/{eggs['id']}", json={"grams": 120}).json()
        assert whole["items"][0]["kcal"] == 216.0
        assert whole["items"][0]["left_share"] is None
        assert whole["items"][0]["served_grams"] is None

        # Removing the after photo counts every line whole again and unlinks the picture.
        client.patch(f"/api/food/items/{eggs['id']}", json={"grams": 100})
        assert await _attachments(maker, meal["note_id"]) == 2
        _after(client, meal["id"], "white")
        await _run_leftovers(maker, tmp_path, HALF_THE_EGGS)
        assert client.get(f"/api/food/meals/{meal['id']}").json()["kcal"] == 200.0
        removed = client.delete(f"/api/food/meals/{meal['id']}/after")
        assert removed.status_code == 200
        whole = removed.json()
        assert whole["after_photo_attachment_id"] is None and whole["leftovers_status"] is None
        assert whole["kcal"] == 290.0
        assert all(i["left_share"] is None for i in whole["items"])
        assert await _attachments(maker, meal["note_id"]) == 1
    finally:
        client.__exit__(None, None, None)


async def test_a_failed_pass_is_tried_again_and_a_stale_job_writes_nothing(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        meal = _new_meal(client)
        await _run_estimates(maker, tmp_path, ANSWER)
        assert client.post(f"/api/food/meals/{meal['id']}/leftovers").status_code == 409

        _after(client, meal["id"])
        await _run_leftovers(maker, tmp_path, "not json at all {")
        failed = client.get(f"/api/food/meals/{meal['id']}").json()
        # An unreadable answer fails the pass and leaves the plate counted whole.
        assert failed["leftovers_status"] == "failed" and failed["kcal"] == 290.0
        retried = client.post(f"/api/food/meals/{meal['id']}/leftovers")
        assert retried.status_code == 200
        assert retried.json()["leftovers_status"] == "estimating"
        await _run_leftovers(maker, tmp_path, HALF_THE_EGGS)
        assert client.get(f"/api/food/meals/{meal['id']}").json()["kcal"] == 200.0
        assert client.post(f"/api/food/meals/{meal['id']}/leftovers").status_code == 409

        # A job queued for a photo since removed finds nothing to do.
        _after(client, meal["id"], "black")
        client.delete(f"/api/food/meals/{meal['id']}/after")
        fake = await _run_leftovers(maker, tmp_path, HALF_THE_EGGS)
        assert fake.calls == []
        assert client.get(f"/api/food/meals/{meal['id']}").json()["kcal"] == 290.0
    finally:
        client.__exit__(None, None, None)


async def test_a_recount_of_a_waiting_meal_judges_its_new_lines_again(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        meal = _new_meal(client)
        await _run_estimates(maker, tmp_path, ANSWER)
        _after(client, meal["id"])
        await _run_leftovers(maker, tmp_path, HALF_THE_EGGS)
        assert client.get(f"/api/food/meals/{meal['id']}").json()["kcal"] == 200.0

        # Retyping a waiting meal recounts it; the same job then judges the new lines.
        assert (
            client.put(f"/api/food/meals/{meal['id']}/note", json={"note": "eggs"}).status_code
            == 200
        )
        fake = FakeLlmClient([json.dumps(ANSWER), json.dumps(HALF_THE_EGGS)])
        from jbrain.food.estimate import FoodEstimator

        router = LlmRouter({"local": fake}, {MEAL_TASK: ("local", "test-vision")})
        estimator = FoodEstimator(maker, FsBlobStore(tmp_path), router)
        model_calls.configure(maker, source="worker")
        async with scoped_session(maker, queue.SYSTEM_CTX) as s:
            [row] = (
                await s.execute(
                    text(
                        "UPDATE app.jobs SET status = 'done' WHERE kind = 'food_estimate'"
                        " AND status = 'queued' RETURNING payload, principal_id, domain_code"
                    )
                )
            ).all()
        job = queue.Job(
            id=str(uuid.uuid4()),
            kind="food_estimate",
            payload=row.payload,
            attempts=0,
            max_attempts=1,
            principal_id=str(row.principal_id),
            domain_code=row.domain_code,
        )
        await estimator.estimate(job.payload, resolve_exec_context(job))
        model_calls.reset()
        # The estimate counts from the before picture only; the pass sees both.
        assert [len(c["images"]) for c in fake.calls] == [1, 2]
        done = client.get(f"/api/food/meals/{meal['id']}").json()
        assert done["leftovers_status"] == "ready" and done["kcal"] == 200.0
    finally:
        client.__exit__(None, None, None)


async def test_a_pass_overtaken_by_a_recount_or_an_owner_fix_keeps_theirs(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        meal = _new_meal(client)
        await _run_estimates(maker, tmp_path, ANSWER)
        _after(client, meal["id"])
        repo = FoodRepo(maker)
        inp = await repo.leftovers_input(OWNER, meal["id"])
        assert inp is not None

        # The owner fixes the eggs while the pass runs: their numbers stand.
        eggs = client.get(f"/api/food/meals/{meal['id']}").json()["items"][0]
        client.patch(f"/api/food/items/{eggs['id']}", json={"grams": 80})
        shares = {line.item_id: 0.5 for line in inp.lines}
        done = await repo.apply_leftovers(OWNER, inp, shares, "half of each")
        assert done is not None
        assert [(i["grams"], i["kcal"]) for i in done.model_dump()["items"]] == [
            (80.0, 144.0),
            (20.0, 55.0),
        ]

        # A retext recounts the waiting meal: a pass that read the old lines writes nothing.
        _after(client, meal["id"], "black")
        stale = await repo.leftovers_input(OWNER, meal["id"])
        assert stale is not None
        client.put(f"/api/food/meals/{meal['id']}/note", json={"note": "eggs"})
        await _run_estimates(maker, tmp_path, ANSWER)
        # The recount's own pass has not landed yet: its lines await it.
        async with scoped_session(maker, OWNER) as s:
            await s.execute(
                text("UPDATE app.food_meals SET leftovers_status = 'estimating' WHERE id = :i"),
                {"i": meal["id"]},
            )
        assert await repo.apply_leftovers(OWNER, stale, {}, "stale") is None
        await repo.fail_leftovers(OWNER, stale)
        after = client.get(f"/api/food/meals/{meal['id']}").json()
        assert after["leftovers_status"] == "estimating" and after["leftovers_note"] is None
    finally:
        client.__exit__(None, None, None)


async def test_the_after_photo_deleted_or_moved_away_never_leaves_a_line_scaled(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        meal = _new_meal(client)
        await _run_estimates(maker, tmp_path, ANSWER)
        assert client.post(f"/api/food/meals/{meal['id']}/approve").status_code == 200
        after_id = _after(client, meal["id"]).json()["after_photo_attachment_id"]
        await _run_leftovers(maker, tmp_path, HALF_THE_EGGS)
        assert client.get(f"/api/food/meals/{meal['id']}").json()["kcal"] == 200.0

        # Unlinked through the notes API, the picture takes its leftovers with it.
        assert client.delete(f"/api/attachments/{after_id}").status_code in (200, 204)
        whole = client.get(f"/api/food/meals/{meal['id']}").json()
        assert whole["after_photo_attachment_id"] is None and whole["leftovers_status"] is None
        assert whole["kcal"] == 290.0

        # A meal moved out of the food log mid-pass is failed, not left spinning, and is
        # refused a retry the narrowed job could never run.
        _after(client, meal["id"], "black")
        moved = client.patch(f"/api/notes/{meal['note_id']}", json={"domain": "health"})
        assert moved.status_code == 200, moved.text
        async with scoped_session(maker, OWNER) as s:
            status = (
                await s.execute(
                    text("SELECT leftovers_status FROM app.food_meals WHERE id = :i"),
                    {"i": meal["id"]},
                )
            ).scalar_one()
        assert status == "failed"
        assert client.post(f"/api/food/meals/{meal['id']}/leftovers").status_code == 409
        assert _after(client, meal["id"], "white").status_code == 409
    finally:
        client.__exit__(None, None, None)
