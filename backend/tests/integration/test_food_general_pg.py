"""Migration 0395 against real Postgres (FOOD_TRACKER_PLAN.md F5): the tracker's move from
`health` to `general`, table by table, and back.

The catalog test walks every `app` table that carries both a domain and a key to a note,
and fails on one this migration has not been taught about: a new note-keyed table must be
classified here (and handled in the migration) before it can ship.
"""

import importlib.util
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text

from tests.conftest import docker_available
from tests.integration.test_rls import (  # noqa: F401
    _admin_url,
    _Cluster,
    _pg_cluster,
    database_url,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

_MIGRATION = (
    Path(__file__).parents[2] / "migrations" / "versions" / "0395_food_general_sleep_heart.py"
)

# Every app table holding a domain and a note key (directly, or through a chunk, an attachment or a
# wiki section), and what 0395 does with a tracker note's rows in it. (`notes` itself moves
# too; it is the key, so the walk does not list it.)
_MOVED = {
    "attachments",
    "attachment_extracts",  # through its attachment
    "note_clarifications",
    "wiki_source_exclusions",
    "food_meals",
    "weight_entries",
}
# Re-derived: deleted, and rebuilt by ingest in the note's new domain.
_REDERIVED = {
    "chunks",
    "entity_mentions",
    "facts",
    "note_analysis",
    "temporal_tokens",
    "wiki_citations",
    # A section's index row is the wiki's own, rebuilt with the article it indexes.
    "wiki_index",
}
# Medical rows: a tracker note sources none, and the migration aborts if one does.
_LEFT = {"appointments", "appointment_locations", "encounters", "lab_results"}


@pytest.fixture
def conn(database_url: str, _pg_cluster: _Cluster) -> Iterator[sqlalchemy.Connection]:  # noqa: F811
    """A superuser connection, as alembic runs, inside one transaction rolled back after
    the test: the DDL with it, so the module's database is left at head."""
    dbname = database_url.rsplit("/", 1)[-1]
    engine = sqlalchemy.create_engine(_admin_url(_pg_cluster, dbname, driver="psycopg"))
    with engine.connect() as c:
        tx = c.begin()
        try:
            yield c
        finally:
            tx.rollback()
    engine.dispose()


def _module() -> Any:
    spec = importlib.util.spec_from_file_location("migration_0395_pg", _MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(conn: sqlalchemy.Connection, step: str) -> None:
    with Operations.context(MigrationContext.configure(conn)):
        getattr(_module(), step)()


def _one(conn: sqlalchemy.Connection, sql: str, **params: Any) -> Any:
    return conn.execute(text(sql), params).scalar_one()


def test_every_note_keyed_table_is_classified(conn: sqlalchemy.Connection) -> None:
    keyed = set(
        conn.execute(
            text(
                "SELECT d.table_name FROM information_schema.columns d"
                " JOIN information_schema.tables t ON t.table_schema = d.table_schema"
                "  AND t.table_name = d.table_name AND t.table_type = 'BASE TABLE'"
                " WHERE d.table_schema = 'app' AND d.column_name = 'domain_code'"
                " AND EXISTS (SELECT 1 FROM information_schema.columns k"
                "  WHERE k.table_schema = 'app' AND k.table_name = d.table_name"
                "  AND k.column_name IN ('note_id', 'source_note_id', 'chunk_id',"
                "  'attachment_id', 'section_id'))"
            )
        ).scalars()
    )
    # wiki_index keys on a section; every other section-keyed table is the wiki's and
    # domain-less, so the walk catches only it.
    assert keyed == _MOVED | _REDERIVED | _LEFT, (
        f"new: {sorted(keyed - _MOVED - _REDERIVED - _LEFT)},"
        f" gone: {sorted((_MOVED | _REDERIVED | _LEFT) - keyed)}"
    )


def _note(conn: sqlalchemy.Connection, domain: str, body: str, state: str = "indexed") -> str:
    nid = str(uuid.uuid4())
    conn.execute(
        text(
            "INSERT INTO app.notes (id, client_id, domain_code, body, ingest_state)"
            " VALUES (:id, :cid, :d, :b, :s)"
        ),
        {"id": nid, "cid": f"mig-{nid}", "d": domain, "b": body, "s": state},
    )
    return nid


def _seed_health_tracker(conn: sqlalchemy.Connection) -> dict[str, str]:
    """A logged meal with a photo, an extract, an answer, a chunk and a fact (which another
    note's fact supersedes into), a held meal, a weigh-in, a usual and a favourite: the
    tracker as F4 left it, all in health."""
    ids: dict[str, str] = {
        "meal_note": _note(conn, "health", "2 eggs"),
        "held_note": _note(conn, "health", "Meal photo", "held"),
        "weight_note": _note(conn, "health", "Weight 183 lb"),
        "other_note": _note(conn, "general", "I moved to Leeds"),
    }
    one = lambda sql, **p: str(conn.execute(text(sql), p).scalar_one())  # noqa: E731
    ids["meal"] = one(
        "INSERT INTO app.food_meals (source_note_id, eaten_at, meal_label, domain_code,"
        " approved_at) VALUES (:n, now(), 'breakfast', 'health', now()) RETURNING id",
        n=ids["meal_note"],
    )
    ids["item"] = one(
        "INSERT INTO app.food_items (meal_id, name, source, domain_code)"
        " VALUES (:m, 'eggs', 'model', 'health') RETURNING id",
        m=ids["meal"],
    )
    ids["held"] = one(
        "INSERT INTO app.food_meals (source_note_id, eaten_at, meal_label, domain_code)"
        " VALUES (:n, now(), 'lunch', 'health') RETURNING id",
        n=ids["held_note"],
    )
    ids["weight"] = one(
        "INSERT INTO app.weight_entries (source_note_id, measured_at, value, unit, domain_code)"
        " VALUES (:n, now(), 183, 'lb', 'health') RETURNING id",
        n=ids["weight_note"],
    )
    ids["fav"] = one(
        "INSERT INTO app.food_favourites (name, domain_code) VALUES (:n, 'health') RETURNING id",
        n=f"coffee {uuid.uuid4()}",
    )
    ids["fav_item"] = one(
        "INSERT INTO app.food_favourite_items (favourite_id, name, domain_code)"
        " VALUES (:f, 'coffee', 'health') RETURNING id",
        f=ids["fav"],
    )
    ids["attachment"] = one(
        "INSERT INTO app.attachments (id, note_id, domain_code, sha256, filename, media_type,"
        " size_bytes) VALUES (gen_random_uuid(), :n, 'health', :sha, 'plate.jpg',"
        " 'image/jpeg', 10) RETURNING id",
        n=ids["meal_note"],
        sha=uuid.uuid4().hex,
    )
    ids["extract"] = one(
        "INSERT INTO app.attachment_extracts (id, attachment_id, kind, tool, text, confidence,"
        " source_anchor, domain_code) VALUES (gen_random_uuid(), :a, 'ocr', 'fake:model',"
        " 'eggs', 0.7, 'plate.jpg', 'health') RETURNING id",
        a=ids["attachment"],
    )
    ids["chunk"] = one(
        "INSERT INTO app.chunks (id, note_id, domain_code, granularity, seq, text)"
        " VALUES (gen_random_uuid(), :n, 'health', 'paragraph', 0, '2 eggs') RETURNING id",
        n=ids["meal_note"],
    )
    ids["entity"] = one(
        "INSERT INTO app.entities (id, kind, canonical_name, status, domain_code)"
        " VALUES (gen_random_uuid(), 'Person', 'Me', 'confirmed', 'general') RETURNING id"
    )
    fact = (
        "INSERT INTO app.facts (id, entity_id, predicate, kind, statement, assertion, reported_at,"
        " status, superseded_by, note_id, extractor, prompt_version, domain_code)"
        " VALUES (gen_random_uuid(), :e, 'ate', 'event', 'ate eggs', 'asserted', now(), :st,"
        " :sup, :n, 'fake-model', 'v1', :d) RETURNING id"
    )
    ids["fact"] = one(fact, e=ids["entity"], st="active", sup=None, n=ids["meal_note"], d="health")
    ids["survivor"] = one(
        fact, e=ids["entity"], st="superseded", sup=ids["fact"], n=ids["other_note"], d="general"
    )
    ids["review"] = one(
        "INSERT INTO app.review_items (id, kind, payload, status, domain_code)"
        " VALUES (gen_random_uuid(), 'fact_conflict', cast(:p AS jsonb), 'open', 'health')"
        " RETURNING id",
        p=f'{{"fact_id": "{ids["fact"]}"}}',
    )
    job = (
        "INSERT INTO app.jobs (id, kind, payload, status, domain_code)"
        " VALUES (gen_random_uuid(), :k, cast(:p AS jsonb), :st, 'health') RETURNING id"
    )
    ids["job"] = one(job, k="food_estimate", p=f'{{"meal_id": "{ids["held"]}"}}', st="queued")
    ids["ingest_job"] = one(
        job, k="ingest_note", p=f'{{"note_id": "{ids["meal_note"]}"}}', st="queued"
    )
    # A finished job is history, stamped with the domain it ran in.
    ids["done_job"] = one(
        job, k="ingest_note", p=f'{{"note_id": "{ids["weight_note"]}"}}', st="done"
    )
    return ids


def test_upgrade_moves_the_tracker_and_rederives_its_notes(conn: sqlalchemy.Connection) -> None:
    _run(conn, "downgrade")
    ids = _seed_health_tracker(conn)
    # A note filed under Food by hand in health, with no meal behind it, is not the tracker's.
    stray = _note(conn, "health", "my cholesterol diet")
    _run(conn, "upgrade")

    domain = "SELECT domain_code FROM app.{t} WHERE id = :i"
    for table, key in (
        ("notes", "meal_note"),
        ("notes", "held_note"),
        ("notes", "weight_note"),
        ("food_meals", "meal"),
        ("food_items", "item"),
        ("food_meals", "held"),
        ("weight_entries", "weight"),
        ("food_favourites", "fav"),
        ("food_favourite_items", "fav_item"),
        ("attachments", "attachment"),
        ("attachment_extracts", "extract"),
        ("jobs", "job"),
        ("jobs", "ingest_job"),
    ):
        assert _one(conn, domain.format(t=table), i=ids[key]) == "general", table
    assert _one(conn, domain.format(t="notes"), i=stray) == "health"
    assert _one(conn, domain.format(t="jobs"), i=ids["done_job"]) == "health"

    state = "SELECT ingest_state FROM app.notes WHERE id = :i"
    assert _one(conn, state, i=ids["meal_note"]) == "pending"
    assert _one(conn, state, i=ids["held_note"]) == "held"
    for table, key in (("chunks", "chunk"), ("facts", "fact"), ("review_items", "review")):
        assert _one(conn, f"SELECT count(*) FROM app.{table} WHERE id = :i", i=ids[key]) == 0
    # The other note's fact pointed into the deleted one and is restored, not left dangling.
    survivor = conn.execute(
        text("SELECT status, superseded_by FROM app.facts WHERE id = :i"), {"i": ids["survivor"]}
    ).one()
    assert (survivor.status, survivor.superseded_by) == ("active", None)

    for table in ("sleep_sessions", "heart_daily"):
        assert _one(
            conn, f"SELECT relforcerowsecurity FROM pg_class WHERE oid = 'app.{table}'::regclass"
        )
        assert _one(
            conn,
            "SELECT column_default FROM information_schema.columns WHERE table_schema = 'app'"
            " AND table_name = :t AND column_name = 'domain_code'",
            t=table,
        ).startswith("'general'")


def test_upgrade_aborts_on_a_medical_row_sourced_from_a_tracker_note(
    conn: sqlalchemy.Connection,
) -> None:
    _run(conn, "downgrade")
    ids = _seed_health_tracker(conn)
    conn.execute(
        text(
            "INSERT INTO app.appointments (domain_code, entity_id, title, starts_at,"
            " source_note_id) VALUES ('health', :e, 'Dietitian', now(), :n)"
        ),
        {"e": ids["entity"], "n": ids["meal_note"]},
    )
    with pytest.raises(RuntimeError, match="never moved out of health"):
        _run(conn, "upgrade")


def test_downgrade_moves_the_rows_back_and_drops_the_new_tables(
    conn: sqlalchemy.Connection,
) -> None:
    note = _note(conn, "general", "toast")
    meal = conn.execute(
        text(
            "INSERT INTO app.food_meals (source_note_id, eaten_at, meal_label)"
            " VALUES (:n, now(), 'snack') RETURNING id"
        ),
        {"n": note},
    ).scalar_one()
    fav = conn.execute(
        text("INSERT INTO app.food_favourites (name) VALUES (:n) RETURNING id"),
        {"n": f"toast {uuid.uuid4()}"},
    ).scalar_one()
    conn.execute(text("INSERT INTO app.energy_burned (day, kcal) VALUES ('2026-12-01', 2300)"))
    conn.execute(
        text(
            "INSERT INTO app.sleep_sessions (hc_id, night, start_at, end_at)"
            " VALUES ('n', current_date, now() - interval '8 hours', now())"
        )
    )
    _run(conn, "downgrade")
    assert _one(conn, "SELECT domain_code FROM app.food_meals WHERE id = :i", i=meal) == "health"
    assert _one(conn, "SELECT domain_code FROM app.notes WHERE id = :i", i=note) == "health"
    assert _one(conn, "SELECT domain_code FROM app.food_favourites WHERE id = :i", i=fav) == (
        "health"
    )
    assert _one(conn, "SELECT count(*) FROM app.energy_burned WHERE domain_code <> 'health'") == 0
    assert _one(conn, "SELECT to_regclass('app.sleep_sessions')") is None
    assert _one(conn, "SELECT to_regclass('app.heart_daily')") is None
