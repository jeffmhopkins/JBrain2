"""Retyping a meal's description (`PUT /api/food/meals/{id}/note`) against real Postgres: a
meal still waiting keeps its note held and is counted again from the new words; a logged one
keeps its count and only its text and note change, re-read for search."""

import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.db.session import scoped_session
from tests.conftest import docker_available
from tests.integration.test_food_api_pg import ANSWER, _client, _run_estimates
from tests.integration.test_food_api_pg import maker as maker  # noqa: F401
from tests.integration.test_rls import OWNER, database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


def _typed(client, words: str) -> dict:  # noqa: ANN001
    out = client.post(
        "/api/food/meals",
        data={"client_id": f"m-{uuid.uuid4()}", "note": words, "tz_offset_minutes": "-300"},
    )
    assert out.status_code == 201, out.text
    return out.json()


async def _note(maker: async_sessionmaker, note_id: str) -> tuple[str, str]:
    async with scoped_session(maker, OWNER) as s:
        row = (
            await s.execute(
                text("SELECT body, ingest_state FROM app.notes WHERE id = :i"), {"i": note_id}
            )
        ).one()
    return row[0], row[1]


async def _estimates(maker: async_sessionmaker, meal_id: str) -> int:
    async with scoped_session(maker, OWNER) as s:
        return (
            await s.execute(
                text(
                    "SELECT count(*) FROM app.jobs WHERE kind = 'food_estimate'"
                    " AND status = 'queued' AND payload->>'meal_id' = :m"
                ),
                {"m": meal_id},
            )
        ).scalar_one()


async def test_a_waiting_meal_is_counted_again_from_its_new_words(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        meal = _typed(client, "One cup of coffee and a Nestle hazelnut Cramer cup")
        await _run_estimates(maker, tmp_path, ANSWER)
        assert client.get(f"/api/food/meals/{meal['id']}").json()["status"] == "ready"
        words = "One cup of coffee and a Nestle hazelnut creamer cup"
        out = client.put(f"/api/food/meals/{meal['id']}/note", json={"note": f" {words} "})
        assert out.status_code == 200, out.text
        got = out.json()
        assert got["note_text"] == words and got["status"] == "estimating"
        assert got["approved_at"] is None
        assert await _note(maker, meal["note_id"]) == (words, "held")
        assert await _estimates(maker, meal["id"]) == 1
        await _run_estimates(maker, tmp_path, ANSWER)
        assert client.get(f"/api/food/meals/{meal['id']}").json()["status"] == "ready"
        # A typed meal can't be left with no words: it would be a note of nothing.
        empty = client.put(f"/api/food/meals/{meal['id']}/note", json={"note": "  "})
        assert empty.status_code == 422
        missing = client.put(f"/api/food/meals/{uuid.uuid4()}/note", json={"note": "x"})
        assert missing.status_code == 404
    finally:
        client.__exit__(None, None, None)


async def test_a_logged_meal_keeps_its_count_and_changes_only_its_words(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        meal = _typed(client, "two eggs")
        await _run_estimates(maker, tmp_path, ANSWER)
        logged = client.post(f"/api/food/meals/{meal['id']}/approve").json()
        out = client.put(f"/api/food/meals/{meal['id']}/note", json={"note": "two fried eggs"})
        assert out.status_code == 200, out.text
        got = out.json()
        assert got["note_text"] == "two fried eggs" and got["status"] == "ready"
        assert got["kcal"] == logged["kcal"] and got["approved_at"] == logged["approved_at"]
        body, state = await _note(maker, meal["note_id"])
        assert body == "two fried eggs" and state == "pending"
        assert await _estimates(maker, meal["id"]) == 0
    finally:
        client.__exit__(None, None, None)


async def test_an_estimate_counted_before_a_retext_never_lands_after_it(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    """The job that read the old words finishes (or fails) after the owner retyped them: its
    answer is dropped and the meal waits for the job the retext queued."""
    from jbrain.food.logic import ItemDraft
    from jbrain.food.repo import FoodRepo

    client = await _client(database_url, maker, tmp_path)
    try:
        meal = _typed(client, "a coffee")
        repo = FoodRepo(maker)
        old = await repo.estimate_input(OWNER, meal["id"])
        assert old is not None and old.note_text == "a coffee"
        out = client.put(f"/api/food/meals/{meal['id']}/note", json={"note": "two coffees"})
        assert out.status_code == 200, out.text
        stale = [ItemDraft("coffee", 240, 5, 0, 0, 0, "model")]
        assert await repo.apply_estimate(OWNER, meal["id"], stale, "old", old.note_text) is None
        assert await repo.fail_estimate(OWNER, meal["id"], old.note_text) is None
        assert client.get(f"/api/food/meals/{meal['id']}").json()["status"] == "estimating"
        await _run_estimates(maker, tmp_path, ANSWER)
        got = client.get(f"/api/food/meals/{meal['id']}").json()
        assert got["status"] == "ready" and got["note_text"] == "two coffees"
        assert [i["name"] for i in got["items"]] == ["fried eggs", "toast"]
    finally:
        client.__exit__(None, None, None)


async def test_a_meal_whose_note_has_answers_is_not_editable_and_retext_is_refused(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = await _client(database_url, maker, tmp_path)
    try:
        meal = _typed(client, "a sandwich")
        assert meal["note_editable"] is True
        async with scoped_session(maker, OWNER) as s:
            await s.execute(
                text(
                    "INSERT INTO app.note_clarifications (note_id, question, answer, domain_code)"
                    " VALUES (CAST(:n AS uuid), 'Which bread?', 'rye', 'general')"
                ),
                {"n": meal["note_id"]},
            )
        got = client.get(f"/api/food/meals/{meal['id']}").json()
        assert got["note_editable"] is False
        from datetime import datetime, timedelta

        eaten = datetime.fromisoformat(meal["eaten_at"]) - timedelta(minutes=300)
        params = {"date": eaten.date().isoformat(), "tz_offset_minutes": -300}
        day = client.get("/api/food/day", params=params).json()
        assert [m["note_editable"] for m in day["needs_review"] if m["id"] == meal["id"]] == [False]
        out = client.put(f"/api/food/meals/{meal['id']}/note", json={"note": "a rye sandwich"})
        assert out.status_code == 409
        assert client.get(f"/api/food/meals/{meal['id']}").json()["note_text"] == "a sandwich"
    finally:
        client.__exit__(None, None, None)


async def test_a_waiting_meal_moved_out_of_the_food_log_refuses_a_retext(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    """Its recount would run narrowed to the food log and never see it, so it is refused before
    the note changes, and the sheet offers no edit."""
    client = await _client(database_url, maker, tmp_path)
    try:
        meal = _typed(client, "a bagel")
        await _run_estimates(maker, tmp_path, ANSWER)
        async with scoped_session(maker, OWNER) as s:
            await s.execute(
                text(
                    "UPDATE app.food_meals SET domain_code = 'health' WHERE id = CAST(:m AS uuid)"
                ),
                {"m": meal["id"]},
            )
        got = client.get(f"/api/food/meals/{meal['id']}")
        assert got.status_code == 200 and got.json()["note_editable"] is False
        out = client.put(f"/api/food/meals/{meal['id']}/note", json={"note": "two bagels"})
        assert out.status_code == 409 and "moved out of the food log" in out.json()["detail"]
        assert await _note(maker, meal["note_id"]) == ("a bagel", "held")
        assert await _estimates(maker, meal["id"]) == 0
    finally:
        client.__exit__(None, None, None)
