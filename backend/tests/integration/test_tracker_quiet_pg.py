"""The food tracker's notes are quiet, against real Postgres (FOOD_TRACKER_PLAN.md §3).

A logged meal or weigh-in is stored and feeds the tracker, but ingest settles it with no
chunks and no note.ingested, so nothing extracts from it, integrates it or asks about it;
the note stream, search and the notes inbox leave it out; and the purge that clears what
the old pipeline already derived counts by default and deletes only when asked — keeping
the meal, the weigh-in and the note.
"""

import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from jbrain import queue
from jbrain.analysis.tracker_purge import purge_tracker_artifacts
from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.config import Settings
from jbrain.db.session import scoped_session
from jbrain.ingest.pipeline import IngestPipeline
from jbrain.main import create_app
from jbrain.models.note_conversation import NoteConversationRepo
from jbrain.models.notes import MEAL_DESTINATION, WEIGHT_DESTINATION
from jbrain.notes.repo import SqlNotesRepo
from jbrain.search.repo import SqlSearchRepo
from jbrain.storage import FsBlobStore
from tests.conftest import docker_available
from tests.integration.test_analysis_rls import HEALTH_ONLY
from tests.integration.test_note_purge_pg import (
    count,
    seed_conversation,
    seed_entity,
    seed_fact,
    seed_graph_extras,
)
from tests.integration.test_rls import OWNER, database_url  # noqa: F401
from tests.integration.test_search_pg import plant_embedding, vec

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _note(maker: async_sessionmaker[AsyncSession], destination: str | None, body: str) -> str:
    note, _ = await SqlNotesRepo(maker).create_note(
        OWNER, client_id=f"q-{uuid.uuid4()}", domain="general", destination=destination, body=body
    )
    return note.id


async def _row(maker: async_sessionmaker[AsyncSession], note_id: str) -> tuple[str, str, int]:
    async with scoped_session(maker, OWNER) as s:
        r = (
            await s.execute(
                text(
                    "SELECT n.ingest_state, n.integration_state,"
                    " (SELECT count(*) FROM app.chunks c WHERE c.note_id = n.id) AS chunks"
                    " FROM app.notes n WHERE n.id = :id"
                ),
                {"id": note_id},
            )
        ).one()
    return r.ingest_state, r.integration_state, r.chunks


async def test_a_tracker_note_settles_quietly_and_an_ordinary_note_does_not(
    maker: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    # note.ingested is stamped with the owner principal, so the box needs one.
    await service.rotate_owner_key(SqlAuthRepo(maker))
    pipeline = IngestPipeline(maker, FsBlobStore(tmp_path))
    meal = await _note(maker, MEAL_DESTINATION, "quietcoffee oat milk latte")
    weight = await _note(maker, WEIGHT_DESTINATION, "Weight 183.4 lb")
    plain = await _note(maker, None, "loudnote about the garden")
    for nid in (meal, weight, plain):
        await pipeline.ingest_note({"note_id": nid})

    assert await _row(maker, meal) == ("indexed", "skipped", 0)
    assert await _row(maker, weight) == ("indexed", "skipped", 0)
    state, _, chunks = await _row(maker, plain)
    assert state == "indexed" and chunks > 0

    # No embed job and no note.ingested (the event that opens the conversation) for
    # either tracker note; the ordinary note gets both.
    for nid, expected in ((meal, 0), (weight, 0), (plain, 1)):
        assert (
            await count(
                maker,
                "SELECT count(*) FROM app.jobs WHERE kind = 'embed_note'"
                " AND payload->>'note_id' = :n",
                n=nid,
            )
            == expected
        )
        assert (
            await count(
                maker,
                "SELECT count(*) FROM app.events WHERE type = 'note.ingested'"
                " AND payload->>'note_id' = :n",
                n=nid,
            )
            == expected
        )
    # Read as analyzed, so no "analyzing…" chip sticks to it.
    info = await SqlNotesRepo(maker).get_note(OWNER, meal)
    assert info is not None and info.analyzed and info.ingest_state == "indexed"


async def test_the_integration_reconciler_never_opens_a_tracker_conversation(
    maker: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    """Old tracker notes are indexed and not integrated; the sweep must not pick them up."""
    meal = await _note(maker, MEAL_DESTINATION, "x")
    async with scoped_session(maker, OWNER) as s:
        await s.execute(
            text(
                "UPDATE app.notes SET ingest_state = 'indexed',"
                " integration_state = 'pending_integration' WHERE id = :id"
            ),
            {"id": meal},
        )
    await queue.backfill_pending_integration(maker, OWNER, limit=1000)
    assert (
        await count(
            maker,
            "SELECT count(*) FROM app.jobs WHERE kind = 'note_converse'"
            " AND payload->>'note_id' = :n",
            n=meal,
        )
        == 0
    )


async def test_the_stream_search_and_inbox_leave_tracker_notes_out(
    maker: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    # A tracker note indexed BEFORE the rule: chunked, and asking a question.
    old_meal = await _note(maker, MEAL_DESTINATION, "zanzibarcrumpet breakfast")
    async with scoped_session(maker, OWNER) as s:
        await s.execute(
            text(
                "INSERT INTO app.chunks (id, note_id, domain_code, granularity, seq, text)"
                " VALUES (gen_random_uuid(), :n, 'general', 'paragraph', 0,"
                " 'zanzibarcrumpet breakfast')"
            ),
            {"n": old_meal},
        )
    await seed_conversation(maker, old_meal)
    plain = await _note(maker, None, "zanzibarcrumpet recipe idea")
    await IngestPipeline(maker, FsBlobStore(tmp_path)).ingest_note({"note_id": plain})

    listed = {n.id for n in await SqlNotesRepo(maker).list_notes(OWNER, limit=500, before=None)}
    assert plain in listed and old_meal not in listed

    hits = await SqlSearchRepo(maker).fts_search(OWNER, "zanzibarcrumpet", None, 50)
    assert {h.note_id for h in hits} == {plain}
    # The dense leg too: the old meal's chunk is the nearest vector there is, and is hidden.
    await plant_embedding(maker, old_meal, vec(1.0))
    await plant_embedding(maker, plain, vec(0.0, 1.0))
    dense = await SqlSearchRepo(maker).dense_search(OWNER, vec(1.0), None, 500)
    dense_notes = {h.note_id for h in dense}
    assert plain in dense_notes and old_meal not in dense_notes

    async with scoped_session(maker, OWNER) as s:
        inbox = await NoteConversationRepo().notes_inbox(s, limit=500)
    assert old_meal not in {e.note_id for e in inbox}


async def _dirty_tracker_note(maker: async_sessionmaker[AsyncSession]) -> dict[str, str]:
    """A meal note with what the old pipeline left on it: a chunk, a mention and a fact
    on a food-only provisional entity, a token, an analysis row and an open question —
    plus the meal row itself, which the purge must keep."""
    note = await _note(maker, MEAL_DESTINATION, "Meal photo")
    meal = str(uuid.uuid4())
    async with scoped_session(maker, OWNER) as s:
        await s.execute(
            text(
                "INSERT INTO app.food_meals (id, source_note_id, eaten_at, meal_label)"
                " VALUES (:id, :nid, now(), 'breakfast')"
            ),
            {"id": meal, "nid": note},
        )
    entity = await seed_entity(maker, f"Oat latte {note[:6]}")
    await seed_graph_extras(maker, note, entity)
    fact = await seed_fact(maker, note, entity, predicate="ate")
    session = await seed_conversation(maker, note)
    episode = str(uuid.uuid4())
    async with scoped_session(maker, OWNER) as s:
        await s.execute(
            text(
                "INSERT INTO app.agent_episodes (id, body, domain_scopes)"
                " VALUES (:id, 'he had an oat latte', ARRAY['general'])"
            ),
            {"id": episode},
        )
        await s.execute(
            text(
                "INSERT INTO app.agent_episode_refs (id, episode_id, note_id)"
                " VALUES (gen_random_uuid(), :e, :n)"
            ),
            {"e": episode, "n": note},
        )
    return {
        "episode": episode,
        "note": note,
        "meal": meal,
        "entity": entity,
        "fact": fact,
        "session": session,
    }


async def test_the_purge_counts_by_default_and_changes_nothing(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _dirty_tracker_note(maker)
    report = await purge_tracker_artifacts(maker, OWNER)
    assert report.dry_run and report.purged_notes == 0
    assert report.facts >= 1 and report.chunks >= 1 and report.mentions >= 1
    assert report.open_conversations >= 1 and report.orphan_entities >= 1
    assert report.episodes >= 1
    assert await count(maker, "SELECT count(*) FROM app.facts WHERE id = :f", f=seeded["fact"])
    assert await count(maker, "SELECT count(*) FROM app.entities WHERE id = :e", e=seeded["entity"])


async def test_the_purge_clears_the_graph_and_keeps_the_meal_note_and_thread(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _dirty_tracker_note(maker)
    # An ordinary note's graph is not the purge's business.
    plain = await _note(maker, None, "ordinary")
    other = await seed_entity(maker, f"Neighbor {plain[:6]}")
    await seed_graph_extras(maker, plain, other)
    plain_fact = await seed_fact(maker, plain, other)

    report = await purge_tracker_artifacts(maker, OWNER, dry_run=False)
    assert not report.dry_run and report.purged_notes >= 1

    note = seeded["note"]
    for table in ("facts", "entity_mentions", "temporal_tokens", "chunks", "note_analysis"):
        assert (
            await count(maker, f"SELECT count(*) FROM app.{table} WHERE note_id = :n", n=note) == 0
        ), table
    assert not await count(
        maker, "SELECT count(*) FROM app.entities WHERE id = :e", e=seeded["entity"]
    )
    assert await count(maker, "SELECT count(*) FROM app.food_meals WHERE id = :m", m=seeded["meal"])
    assert await count(
        maker, "SELECT count(*) FROM app.notes WHERE id = :n AND deleted_at IS NULL", n=note
    )
    # Closed, not erased: the transcript survives and the question leaves the inbox.
    assert (
        await count(
            maker,
            "SELECT count(*) FROM app.note_conversations WHERE session_id = :s"
            " AND state = 'failed'",
            s=seeded["session"],
        )
        == 1
    )
    assert await count(
        maker, "SELECT count(*) FROM app.agent_turns WHERE session_id = :s", s=seeded["session"]
    )
    assert await count(maker, "SELECT count(*) FROM app.facts WHERE id = :f", f=plain_fact)
    assert not await count(
        maker, "SELECT count(*) FROM app.agent_episodes WHERE id = :e", e=seeded["episode"]
    )

    again = await purge_tracker_artifacts(maker, OWNER, dry_run=False)
    assert again.purged_notes == 0


async def test_a_narrowed_context_counts_only_what_its_domains_can_see(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    """The purge runs on the caller's RLS scope, so a health-only context sees none of a
    general-domain meal note's artifacts — the reason both routes pass the full owner."""
    await _dirty_tracker_note(maker)
    full = await purge_tracker_artifacts(maker, OWNER)
    narrow = await purge_tracker_artifacts(maker, HEALTH_ONLY)
    assert full.facts >= 1
    assert narrow.facts < full.facts and narrow.chunks < full.chunks


async def test_the_owner_route_defaults_to_a_dry_run(
    maker: async_sessionmaker[AsyncSession],
    database_url: str,  # noqa: F811
    tmp_path: Path,
) -> None:
    seeded = await _dirty_tracker_note(maker)
    key = await service.rotate_owner_key(SqlAuthRepo(maker))
    app = create_app(
        Settings(secure_cookies=False, database_url=database_url, blob_dir=str(tmp_path))
    )
    with TestClient(app) as client:
        login = client.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
        assert login.status_code == 204
        dry = client.post("/api/food/tracker-notes/purge")
        assert dry.status_code == 200, dry.text
        assert dry.json()["dry_run"] is True and dry.json()["facts"] >= 1
        assert await count(maker, "SELECT count(*) FROM app.facts WHERE id = :f", f=seeded["fact"])
        done = client.post("/api/food/tracker-notes/purge", json={"apply": True})
        assert done.status_code == 200 and done.json()["dry_run"] is False
    assert not await count(maker, "SELECT count(*) FROM app.facts WHERE id = :f", f=seeded["fact"])


async def test_the_debug_route_needs_a_token_and_only_apply_deletes(
    maker: async_sessionmaker[AsyncSession],
    database_url: str,  # noqa: F811
    tmp_path: Path,
) -> None:
    seeded = await _dirty_tracker_note(maker)
    repo = SqlAuthRepo(maker)
    await service.rotate_owner_key(repo)
    debug_key, _ = await service.mint_capability(repo, "claude", ttl_hours=1)
    app = create_app(
        Settings(
            secure_cookies=False,
            database_url=database_url,
            debug_access_enabled=True,
            blob_dir=str(tmp_path),
        )
    )
    dbg = {"Authorization": f"Bearer {debug_key}"}
    fact = "SELECT count(*) FROM app.facts WHERE id = :f"
    with TestClient(app) as client:
        assert client.get("/api/debug/tracker-notes").status_code == 401
        assert client.post("/api/debug/tracker-notes/purge").status_code == 401
        dry = client.get("/api/debug/tracker-notes", headers=dbg)
        assert dry.status_code == 200, dry.text
        assert dry.json()["dry_run"] is True and dry.json()["facts"] >= 1
        unasked = client.post("/api/debug/tracker-notes/purge", headers=dbg)
        assert unasked.json()["dry_run"] is True
        assert await count(maker, fact, f=seeded["fact"])
        done = client.post("/api/debug/tracker-notes/purge", headers=dbg, params={"apply": "true"})
        assert done.status_code == 200 and done.json()["purged_notes"] >= 1
    assert not await count(maker, fact, f=seeded["fact"])


async def test_an_entity_an_ordinary_note_also_names_survives_the_purge(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    """Only entities the tracker notes ALONE reference are orphans; one the owner also
    wrote about elsewhere is knowledge, and neither the count nor the apply touches it."""
    meal = await _note(maker, MEAL_DESTINATION, "Meal photo")
    plain = await _note(maker, None, "Lunch with Priya at the noodle bar")
    shared = await seed_entity(maker, f"Noodle bar {meal[:6]}")
    await seed_graph_extras(maker, meal, shared)
    await seed_fact(maker, meal, shared, predicate="ate")
    async with scoped_session(maker, OWNER) as s:
        chunk = str(uuid.uuid4())
        await s.execute(
            text(
                "INSERT INTO app.chunks (id, note_id, domain_code, granularity, seq, text)"
                " VALUES (:id, :n, 'general', 'paragraph', 0, 'Lunch at the noodle bar')"
            ),
            {"id": chunk, "n": plain},
        )
        await s.execute(
            text(
                "INSERT INTO app.entity_mentions (id, entity_id, chunk_id, note_id,"
                " surface_text, char_start, char_end, link_method, domain_code)"
                " VALUES (gen_random_uuid(), :e, :c, :n, 'noodle bar', 13, 23,"
                " 'exact_alias', 'general')"
            ),
            {"e": shared, "c": chunk, "n": plain},
        )
    await purge_tracker_artifacts(maker, OWNER, dry_run=False)
    assert await count(maker, "SELECT count(*) FROM app.entities WHERE id = :e", e=shared)
    assert await count(
        maker, "SELECT count(*) FROM app.entity_mentions WHERE note_id = :n", n=plain
    )
    assert not await count(
        maker, "SELECT count(*) FROM app.entity_mentions WHERE note_id = :n", n=meal
    )


async def test_the_notes_api_refuses_the_tracker_destinations(
    maker: async_sessionmaker[AsyncSession],
    database_url: str,  # noqa: F811
    tmp_path: Path,
) -> None:
    key = await service.rotate_owner_key(SqlAuthRepo(maker))
    app = create_app(
        Settings(secure_cookies=False, database_url=database_url, blob_dir=str(tmp_path))
    )
    meal = await _note(maker, MEAL_DESTINATION, "Meal photo")
    with TestClient(app) as client:
        login = client.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
        assert login.status_code == 204
        for destination in (MEAL_DESTINATION, WEIGHT_DESTINATION):
            made = client.post(
                "/api/notes",
                json={"client_id": f"r-{uuid.uuid4()}", "destination": destination, "body": "x"},
            )
            assert made.status_code == 400, made.text
        plain = client.post("/api/notes", json={"client_id": f"r-{uuid.uuid4()}", "body": "x"})
        assert plain.status_code == 201
        pid = plain.json()["id"]
        assert (
            client.patch(f"/api/notes/{pid}", json={"destination": WEIGHT_DESTINATION}).status_code
            == 400
        )
        # A tracker note cannot be moved off the tracker, nor cleared, through /api/notes.
        for move in ({"destination": "Records"}, {"destination": None}):
            assert client.patch(f"/api/notes/{meal}", json=move).status_code == 400
        # Restating its own destination is not a move, and other edits still work.
        same = client.patch(f"/api/notes/{meal}", json={"destination": MEAL_DESTINATION})
        assert same.status_code == 200, same.text
    async with scoped_session(maker, OWNER) as s:
        dest = (
            await s.execute(text("SELECT destination FROM app.notes WHERE id = :n"), {"n": meal})
        ).scalar_one()
    assert dest == MEAL_DESTINATION


async def test_a_note_that_stops_being_a_tracker_note_is_read_again(
    maker: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    """The API refuses the move, but a `skipped` note that is no longer a tracker note
    must not stay unread: its next ingest flips it to `stale`."""
    meal = await _note(maker, MEAL_DESTINATION, "quietmove soup")
    pipeline = IngestPipeline(maker, FsBlobStore(tmp_path))
    await pipeline.ingest_note({"note_id": meal})
    async with scoped_session(maker, OWNER) as s:
        await s.execute(
            text("UPDATE app.notes SET destination = NULL, ingest_state = 'pending' WHERE id = :n"),
            {"n": meal},
        )
    await pipeline.ingest_note({"note_id": meal})
    state, integration, chunks = await _row(maker, meal)
    assert (state, integration) == ("indexed", "stale") and chunks > 0
