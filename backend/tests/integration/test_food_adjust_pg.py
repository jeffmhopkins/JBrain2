"""A counted meal adjusted in words, and the owner's words with an after photo, end to end
against real Postgres with the vision call faked (FOOD_TRACKER_PLAN.md F9b): the correction
recounts only what it is about, a line the owner weighed keeps its weight, a logged meal stays
on the day as it was until the new lines land, and a failed or overtaken pass changes nothing."""

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain import model_calls, queue
from jbrain.db.session import SessionContext, scoped_session
from jbrain.food.adjust import FOOD_ADJUST_KIND, FoodAdjuster
from jbrain.food.estimate import MEAL_TASK
from jbrain.food.logic import ItemDraft
from jbrain.food.repo import FoodRepo
from jbrain.llm import FakeLlmClient, LlmRouter
from jbrain.storage import FsBlobStore
from jbrain.worker import resolve_exec_context
from tests.conftest import docker_available
from tests.integration.test_food_after_photo_pg import (
    HALF_THE_EGGS,
    _day,
    _new_meal,
    _run_leftovers,
)
from tests.integration.test_food_api_pg import (
    ANSWER,
    _client,
    _jpeg_of,
    _run_estimates,
    maker,  # noqa: F401
)
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

EGGS = {
    "line": 1,
    "name": "fried eggs",
    "grams": 120,
    "kcal": 216,
    "protein_g": 14,
    "carbs_g": 1,
    "fat_g": 17,
    "usual": None,
}
WHOLE_WHEAT = {
    "line": 2,
    "name": "whole wheat toast",
    "grams": 40,
    "kcal": 100,
    "protein_g": 5,
    "carbs_g": 17,
    "fat_g": 1,
    "usual": None,
}
# The eggs handed back exactly as the estimate counted them.
ANSWER_EGGS = {**ANSWER["items"][0], "line": 1}
TOAST_SWAPPED = {"items": [EGGS, WHOLE_WHEAT], "summary": "Whole wheat toast: 10 kcal less."}


async def _run_adjusts(
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
    *answers: dict[str, Any] | str,
) -> FakeLlmClient:
    """Every queued adjust job, run as the worker would, under the job's narrowed scope."""
    fake = FakeLlmClient([a if isinstance(a, str) else json.dumps(a) for a in answers])
    router = LlmRouter({"local": fake}, {MEAL_TASK: ("local", "test-vision")})
    job_impl = FoodAdjuster(maker, FsBlobStore(tmp_path), router)
    model_calls.configure(maker, source="worker")
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        rows = (
            await s.execute(
                text(
                    "UPDATE app.jobs SET status = 'done' WHERE kind = :kind"
                    " AND status = 'queued' RETURNING id, payload, principal_id, domain_code"
                ),
                {"kind": FOOD_ADJUST_KIND},
            )
        ).all()
    for row in rows:
        job = queue.Job(
            id=str(row.id),
            kind=FOOD_ADJUST_KIND,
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


async def _queued_ctx(maker: async_sessionmaker, meal_id: str) -> SessionContext:  # noqa: F811
    """The scope the worker would run this meal's queued adjust job under."""
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        row = (
            await s.execute(
                text(
                    "SELECT principal_id, domain_code FROM app.jobs WHERE kind = :kind"
                    " AND status = 'queued' AND payload->>'meal_id' = :m"
                ),
                {"kind": FOOD_ADJUST_KIND, "m": meal_id},
            )
        ).one()
    return resolve_exec_context(
        queue.Job(
            id="peek",
            kind=FOOD_ADJUST_KIND,
            payload={"meal_id": meal_id},
            attempts=0,
            max_attempts=1,
            principal_id=str(row.principal_id),
            domain_code=row.domain_code,
        )
    )


def _approve(client: TestClient, meal_id: str) -> dict[str, Any]:
    approved = client.post(f"/api/food/meals/{meal_id}/adjust/approve")
    assert approved.status_code == 200, approved.text
    return approved.json()


def _adjust(client: TestClient, meal_id: str, said: str) -> Any:
    return client.post(f"/api/food/meals/{meal_id}/adjust", json={"text": said})


async def _logged(client: TestClient, maker: async_sessionmaker, tmp_path: Path) -> dict:  # noqa: F811
    meal = _new_meal(client)
    await _run_estimates(maker, tmp_path, ANSWER)
    assert client.post(f"/api/food/meals/{meal['id']}/approve").status_code == 200
    return client.get(f"/api/food/meals/{meal['id']}").json()


async def test_a_correction_recounts_only_what_it_is_about(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        meal = _new_meal(client)
        # Nothing counted yet, so nothing to correct.
        assert _adjust(client, meal["id"], "it was whole wheat").status_code == 409
        await _run_estimates(maker, tmp_path, ANSWER)
        assert client.post(f"/api/food/meals/{meal['id']}/approve").status_code == 200
        eggs_id = client.get(f"/api/food/meals/{meal['id']}").json()["items"][0]["id"]
        # The owner weighed the eggs: that line is theirs now.
        client.patch(f"/api/food/items/{eggs_id}", json={"grams": 120})
        assert _day(client)["totals"]["kcal"] == 326.0

        assert _adjust(client, meal["id"], "   ").status_code == 422
        assert _adjust(client, "00000000-0000-0000-0000-000000000000", "x").status_code == 404
        started = _adjust(client, meal["id"], "  the toast was whole wheat ")
        assert started.status_code == 200, started.text
        waiting = started.json()
        assert waiting["adjust_status"] == "estimating"
        assert waiting["adjust_text"] == "the toast was whole wheat"
        # A logged meal stays counted as it was while the pass runs.
        assert waiting["status"] == "ready"
        assert _day(client)["totals"]["kcal"] == 326.0

        fake = await _run_adjusts(maker, tmp_path, TOAST_SWAPPED)
        [call] = fake.calls
        assert len(call["images"]) == 1
        said = call["user_text"]
        assert "1. fried eggs: 120 g, 216 kcal" in said and "(weighed by the owner)" in said
        assert "2. toast: 40 g, 110 kcal" in said
        assert "<correction>\nthe toast was whole wheat\n</correction>" in said

        # Nothing changes until the owner approves: the sheet shows what would.
        waiting = client.get(f"/api/food/meals/{meal['id']}").json()
        assert waiting["adjust_status"] == "proposed"
        assert waiting["adjust_note"] == "Whole wheat toast: 10 kcal less."
        assert [i["name"] for i in waiting["items"]] == ["fried eggs", "toast"]
        assert waiting["kcal"] == 326.0 and _day(client)["totals"]["kcal"] == 326.0
        proposal = waiting["adjust_proposal"]
        assert [(i["name"], i["kcal"], i["change"]) for i in proposal["items"]] == [
            ("fried eggs", 216.0, "same"),
            ("whole wheat toast", 100.0, "changed"),
        ]
        assert proposal["removed"] == [] and proposal["kcal"] == 316.0

        done = _approve(client, meal["id"])
        assert done["adjust_status"] == "ready" and done["adjust_proposal"] is None
        # Approved once: a second tap has nothing waiting.
        assert client.post(f"/api/food/meals/{meal['id']}/adjust/approve").status_code == 409
        eggs, toast = done["items"]
        # Handed back unchanged: the same row, still the owner's.
        assert eggs["id"] == eggs_id and eggs["source"] == "owner"
        assert (toast["name"], toast["kcal"], toast["source"]) == (
            "whole wheat toast",
            100,
            "model",
        )
        assert done["kcal"] == 316.0
        assert _day(client)["totals"]["kcal"] == 316.0
    finally:
        client.__exit__(None, None, None)


async def test_a_swap_keeps_the_owners_weight_and_a_line_left_out_is_gone(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        meal = await _logged(client, maker, tmp_path)
        eggs_id = meal["items"][0]["id"]
        client.patch(f"/api/food/items/{eggs_id}", json={"grams": 120})
        _adjust(client, meal["id"], "they were egg whites, and I skipped the toast")
        swapped = {
            "items": [
                {**EGGS, "name": "egg whites", "kcal": 62, "fat_g": 0, "carbs_g": 1},
                # A place out of range is a new food, never another line's row.
                {**WHOLE_WHEAT, "line": 9, "name": "black coffee", "grams": 240, "kcal": 2},
            ],
            "summary": "Egg whites, no toast.",
        }
        await _run_adjusts(maker, tmp_path, swapped)
        proposal = client.get(f"/api/food/meals/{meal['id']}").json()["adjust_proposal"]
        assert proposal["removed"] == ["toast"]
        assert [i["change"] for i in proposal["items"]] == ["changed", "new"]
        done = _approve(client, meal["id"])
        whites, coffee = done["items"]
        # A new food at the owner's weight: still the weight they set.
        assert (whites["name"], whites["grams"], whites["source"]) == ("egg whites", 120, "owner")
        assert whites["id"] != eggs_id
        assert (coffee["name"], coffee["source"], coffee["position"]) == (
            "black coffee",
            "model",
            1,
        )
        assert done["kcal"] == 64.0
    finally:
        client.__exit__(None, None, None)


async def test_a_failed_or_overtaken_pass_leaves_the_meal_as_it_was(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        meal = await _logged(client, maker, tmp_path)
        _adjust(client, meal["id"], "whole wheat toast")
        # An answer with no lines never empties a counted meal.
        await _run_adjusts(maker, tmp_path, {"items": [], "summary": "nothing"})
        failed = client.get(f"/api/food/meals/{meal['id']}").json()
        assert failed["adjust_status"] == "failed"
        assert [i["id"] for i in failed["items"]] == [i["id"] for i in meal["items"]]
        assert failed["kcal"] == 290.0

        # A newer correction overtakes one read before it: the older answer writes nothing.
        _adjust(client, meal["id"], "whole wheat toast")
        food = FoodRepo(maker)
        ctx = await _queued_ctx(maker, meal["id"])
        inp = await food.adjust_input(ctx, meal["id"])
        assert inp is not None and inp.text == "whole wheat toast"
        _adjust(client, meal["id"], "rye toast")
        draft = ItemDraft("rye", 40, 100, 4, 18, 1, "model")
        assert await food.propose_adjust(ctx, inp, [(1, draft)], "stale") is None
        assert client.get(f"/api/food/meals/{meal['id']}").json()["adjust_status"] == "estimating"
        # The newer one's own job proposes it; Dismiss drops it and the meal is as it was.
        await _run_adjusts(maker, tmp_path, TOAST_SWAPPED)
        assert client.get(f"/api/food/meals/{meal['id']}").json()["adjust_status"] == "proposed"
        dropped = client.delete(f"/api/food/meals/{meal['id']}/adjust").json()
        assert dropped["adjust_status"] is None and dropped["adjust_proposal"] is None
        assert dropped["kcal"] == 290.0
        assert client.post(f"/api/food/meals/{meal['id']}/adjust/approve").status_code == 409
    finally:
        client.__exit__(None, None, None)


async def test_an_after_note_is_read_and_an_adjusted_meal_is_judged_again(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        meal = await _logged(client, maker, tmp_path)
        too_long = client.post(
            f"/api/food/meals/{meal['id']}/after",
            data={"note": "x" * 1001},
            files={"photo": ("after.jpg", _after_bytes(), "image/jpeg")},
        )
        assert too_long.status_code == 422
        added = client.post(
            f"/api/food/meals/{meal['id']}/after",
            data={"note": " ate the toast, left half the eggs "},
            files={"photo": ("after.jpg", _after_bytes(), "image/jpeg")},
        )
        assert added.status_code == 200, added.text
        assert added.json()["after_note"] == "ate the toast, left half the eggs"
        fake = await _run_leftovers(maker, tmp_path, HALF_THE_EGGS)
        assert "<after>\nate the toast, left half the eggs\n</after>" in fake.calls[0]["user_text"]
        assert client.get(f"/api/food/meals/{meal['id']}").json()["kcal"] == 200.0

        # The correction is of the plate as served, and approving it has the new lines judged
        # against the after photo again.
        _adjust(client, meal["id"], "the toast was whole wheat")
        fake = await _run_adjusts(
            maker,
            tmp_path,
            {"items": [{**EGGS, "grams": 100, "kcal": 180}, WHOLE_WHEAT], "summary": "ok"},
        )
        assert "1. fried eggs: 100 g, 180 kcal" in fake.calls[0]["user_text"]
        # The preview counts what was eaten: half the new eggs line was left, as of the old.
        proposal = client.get(f"/api/food/meals/{meal['id']}").json()["adjust_proposal"]
        assert [i["kcal"] for i in proposal["items"]] == [90.0, 100.0]
        assert proposal["kcal"] == 190.0
        approved = _approve(client, meal["id"])
        assert approved["leftovers_status"] == "estimating"
        fake = await _run_leftovers(maker, tmp_path, HALF_THE_EGGS)
        said = fake.calls[0]["user_text"]
        assert "LAST photo" in said and "<after>" in said
        done = client.get(f"/api/food/meals/{meal['id']}").json()
        assert done["leftovers_status"] == "ready"
        assert done["items"][0]["left_share"] == 0.5
        assert done["kcal"] == 190.0

        # Removing the after photo drops what was said with it.
        cleared = client.delete(f"/api/food/meals/{meal['id']}/after").json()
        assert cleared["after_note"] is None and cleared["kcal"] == 280.0
    finally:
        client.__exit__(None, None, None)


async def test_a_recount_of_a_waiting_meal_drops_its_correction(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        meal = _new_meal(client)
        await _run_estimates(maker, tmp_path, ANSWER)
        assert _adjust(client, meal["id"], "whole wheat").json()["adjust_status"] == "estimating"
        retexted = client.put(f"/api/food/meals/{meal['id']}/note", json={"note": "eggs only"})
        assert retexted.json()["adjust_status"] is None
        # Its pass finds the meal counting afresh and writes nothing.
        fake = await _run_adjusts(maker, tmp_path, TOAST_SWAPPED)
        assert fake.calls == []
        await _run_estimates(maker, tmp_path, ANSWER)
        done = client.get(f"/api/food/meals/{meal['id']}").json()
        assert done["adjust_status"] is None and done["kcal"] == 290.0
    finally:
        client.__exit__(None, None, None)


def _after_bytes() -> bytes:
    return _jpeg_of("gray")


async def test_new_numbers_land_and_the_owners_edits_mid_pass_win(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        meal = await _logged(client, maker, tmp_path)
        eggs_id, toast_id = (i["id"] for i in meal["items"])
        # Same food, same weight, new numbers: the numbers land, not the old row.
        _adjust(client, meal["id"], "fried in olive oil")
        richer = {**EGGS, "grams": 100, "kcal": 220, "fat_g": 19}
        plain_toast = {**WHOLE_WHEAT, "name": "toast", "kcal": 110, "protein_g": 4}
        plain_toast |= {"carbs_g": 20, "fat_g": 2}
        await _run_adjusts(maker, tmp_path, {"items": [richer, plain_toast], "summary": "oil"})
        done = _approve(client, meal["id"])
        eggs, toast = done["items"]
        assert eggs["id"] != eggs_id and eggs["kcal"] == 220
        assert toast["id"] == toast_id
        eggs_id = eggs["id"]

        # The owner edits before approving: the edited line keeps their numbers, a deleted one
        # stays gone, and one they added stays.
        _adjust(client, meal["id"], "it was rye toast")
        food = FoodRepo(maker)
        ctx = await _queued_ctx(maker, meal["id"])
        inp = await food.adjust_input(ctx, meal["id"])
        assert inp is not None
        rye = ItemDraft("rye toast", 40, 100, 4, 18, 1, "model")
        whites = ItemDraft("egg whites", 100, 52, 11, 1, 0, "model")
        assert await food.propose_adjust(ctx, inp, [(0, whites), (1, rye)], "rye") is not None
        client.patch(f"/api/food/items/{eggs_id}", json={"grams": 50})
        client.delete(f"/api/food/items/{toast_id}")
        client.post(f"/api/food/meals/{meal['id']}/items", json={"name": "juice", "kcal": 80})
        preview = client.get(f"/api/food/meals/{meal['id']}").json()["adjust_proposal"]
        assert [(i["name"], i["change"]) for i in preview["items"]] == [
            ("fried eggs", "same"),
            ("juice", "same"),
        ]
        out = _approve(client, meal["id"])
        assert [(i["name"], i["kcal"]) for i in out["items"]] == [
            ("fried eggs", 110.0),
            ("juice", 80.0),
        ]
        assert [i["position"] for i in out["items"]] == [0, 1]

        # A recount since the proposal was read makes it stale.
        _adjust(client, meal["id"], "it was rye toast")
        await _run_adjusts(maker, tmp_path, {"items": [{**EGGS, "line": 1}], "summary": "x"})
        async with scoped_session(maker, ctx) as s:
            await s.execute(
                text("UPDATE app.food_meals SET estimate_run = estimate_run + 1 WHERE id = :m"),
                {"m": meal["id"]},
            )
        stale = client.post(f"/api/food/meals/{meal['id']}/adjust/approve")
        assert stale.status_code == 409
    finally:
        client.__exit__(None, None, None)


async def test_an_after_photo_landing_while_a_change_waits_leaves_it_whole(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        meal = await _logged(client, maker, tmp_path)
        _adjust(client, meal["id"], "the toast was whole wheat")
        await _run_adjusts(maker, tmp_path, TOAST_SWAPPED | {"items": [ANSWER_EGGS, WHOLE_WHEAT]})
        added = client.post(
            f"/api/food/meals/{meal['id']}/after",
            files={"photo": ("after.jpg", _after_bytes(), "image/jpeg")},
        )
        assert added.status_code == 200
        half_of_each = {"lines": [{"line": 1, "left": 0.5}, {"line": 2, "left": 0.5}]}
        await _run_leftovers(maker, tmp_path, half_of_each | {"summary": "half left"})
        # The leftovers moved the toast, not the owner: approving still swaps it.
        done = _approve(client, meal["id"])
        assert [i["name"] for i in done["items"]] == ["fried eggs", "whole wheat toast"]
        assert done["leftovers_status"] == "estimating"
    finally:
        client.__exit__(None, None, None)
