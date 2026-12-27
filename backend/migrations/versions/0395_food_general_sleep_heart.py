"""The tracker moves to `general`, and gains sleep and heart rate (FOOD_TRACKER_PLAN.md F5).

The owner, 2026-12-27: these are personal statistics for the ordinary Jerv, and `health` is
for medical records. So every tracker row and the notes behind it move to `general`, the one
domain every owner session that reads anything can read.

What moves with a tracker note, table by table (the plan's F5 table; the catalog test
`test_food_general_pg` keeps this list whole):

- moved: `notes`, `attachments`, `attachment_extracts` (by attachment), `note_clarifications`,
  `wiki_source_exclusions` (an exclusion the owner made still holds), and the tracker's own
  rows. A meal's lines follow it, and a favourite's lines follow it, by their composite
  keys' ON UPDATE CASCADE.
- re-derived: chunks, entity mentions, temporal tokens, facts, note analysis rows and wiki
  citations are deleted and the note set back to `pending`, so ingest rebuilds them in the
  note's new domain. Not moved in place: mentions, facts and citations hang off chunks with
  their own domains and triggers (0046's citation firewall wants a citation's domain equal to
  its chunk's). The facts go the way the note purge takes them (`analysis/purge.py`): a
  surviving fact whose supersession chain ran through one is re-attached past it, or restored
  when the chain dies inside them, and review cards naming them go. The cited articles'
  entities are marked unbuilt so the wiki rebuilds them.
- left: medical rows (`appointments`, `appointment_locations`, `encounters`, `lab_results`)
  stay in `health`. A tracker note never sources one; if one does the migration aborts rather
  than move a medical row.

`sleep_sessions` and `heart_daily` are device telemetry like `energy_burned` (0393): no note
behind them, `general` from creation, fenced the same way.

The downgrade moves the rows written since the upgrade back to `health` the same way and
drops the two new tables, which the phone sends again on its next sync after an upgrade.

Revision ID: 0395
Revises: 0394
Create Date: 2026-12-27
"""

from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "0395"
down_revision = "0394"
branch_labels = None
depends_on = None

# Every tracker table, each holding its own domain_code. The lines (`food_items`,
# `food_favourite_items`) follow their parents by ON UPDATE CASCADE; their default moves here.
_TRACKER = (
    "food_meals",
    "food_items",
    "food_usuals",
    "food_favourites",
    "food_favourite_items",
    "weight_entries",
    "energy_burned",
)
_PARENTS = ("food_meals", "food_usuals", "food_favourites", "weight_entries", "energy_burned")
_MEDICAL = ("appointments", "appointment_locations", "encounters", "lab_results")
# review_items payload keys that name a fact (analysis/purge.py `_FACT_PAYLOAD_KEYS`).
_FACT_KEYS = ("fact_id", "fact_a", "fact_b", "source_fact_id")
_CHAIN_CAP = 32


def _notes(src: str) -> str:
    """The notes behind the tracker's rows that sit in `src`: exactly those named by a meal or
    a weigh-in, never anything filed under `Food` by destination alone. One the owner moved
    to another domain by hand stays where he put it."""
    return (
        "SELECT n.id FROM app.notes n WHERE n.domain_code = '" + src + "' AND n.id IN"
        " (SELECT source_note_id FROM app.food_meals"
        " UNION SELECT source_note_id FROM app.weight_entries)"
    )


def _fence(table: str) -> None:
    op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE app.{table} FORCE  ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY {table}_domain ON app.{table}
        USING (app.has_domain_scope(domain_code))
        WITH CHECK (app.has_domain_scope(domain_code))
        """
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON app.{table} TO jbrain_app")


def _refuse_medical(conn: Any, notes: str) -> None:
    """A tracker note sources no medical row; if one does, stop rather than move it."""
    for table in _MEDICAL:
        hit = conn.execute(
            sa.text(f"SELECT count(*) FROM app.{table} WHERE source_note_id IN ({notes})")  # noqa: S608
        ).scalar_one()
        if hit:
            raise RuntimeError(
                f"{hit} {table} row(s) are sourced from a food or weight note; "
                "a medical row is never moved out of health"
            )
    hit = conn.execute(
        sa.text(
            "SELECT count(*) FROM app.lab_results WHERE source_fact_id IN"  # noqa: S608
            f" (SELECT id FROM app.facts WHERE note_id IN ({notes}))"
        )
    ).scalar_one()
    if hit:
        raise RuntimeError(f"{hit} lab_results row(s) rest on a food or weight note's fact")


def _repair_chains(conn: Any, notes: str) -> None:
    """Facts outside the tracker notes whose `superseded_by` points at one of theirs: the
    purge's `repair_chains`, re-attached to the first survivor down the chain, or restored
    when the chain dies among the doomed facts."""
    doomed = {
        row.id: (row.superseded_by, row.valid_from)
        for row in conn.execute(
            sa.text(
                "SELECT id, superseded_by, valid_from FROM app.facts"  # noqa: S608
                f" WHERE note_id IN ({notes})"
            )
        )
    }
    if not doomed:
        return
    survivors = conn.execute(
        sa.text(
            "SELECT id, superseded_by, status, valid_to FROM app.facts"
            " WHERE superseded_by = ANY(:doomed) AND NOT (id = ANY(:doomed))"
        ),
        {"doomed": list(doomed)},
    ).all()
    for s in survivors:
        target, seen = s.superseded_by, 0
        while target in doomed and seen < _CHAIN_CAP:
            target, seen = doomed[target][0], seen + 1
        if target is not None and target not in doomed:
            conn.execute(
                sa.text("UPDATE app.facts SET superseded_by = :t WHERE id = :i"),
                {"t": target, "i": s.id},
            )
            continue
        reopen = s.valid_to is not None and s.valid_to == doomed[s.superseded_by][1]
        conn.execute(
            sa.text(
                "UPDATE app.facts SET superseded_by = NULL,"
                " status = CASE WHEN status = 'superseded' THEN 'active' ELSE status END,"
                " valid_to = CASE WHEN :reopen THEN NULL ELSE valid_to END"
                " WHERE id = :i"
            ),
            {"i": s.id, "reopen": reopen},
        )


def _rederive(notes: str) -> None:
    """Delete what ingest derives from the tracker notes, so it is rebuilt in their domain."""
    conn = op.get_bind()
    chunks = f"SELECT id FROM app.chunks WHERE note_id IN ({notes})"  # noqa: S608
    facts = f"SELECT id FROM app.facts WHERE note_id IN ({notes})"  # noqa: S608
    # The articles whose sections cite these notes rebuild: their entities go unbuilt.
    op.execute(
        f"""
        UPDATE app.entities SET wiki_built = false WHERE id IN (
            SELECT a.entity_ref FROM app.wiki_citations c
            JOIN app.wiki_revisions r ON r.id = c.revision_id
            JOIN app.wiki_sections s ON s.id = r.section_id
            JOIN app.wiki_articles a ON a.id = s.article_id
            WHERE a.entity_ref IS NOT NULL
              AND (c.note_id IN ({notes}) OR c.chunk_id IN ({chunks}) OR c.fact_id IN ({facts}))
        )
        """
    )
    op.execute(
        f"DELETE FROM app.wiki_citations WHERE note_id IN ({notes}) OR chunk_id IN ({chunks})"
    )
    _repair_chains(conn, notes)
    keys = " OR ".join(f"payload->>'{k}' IN (SELECT id::text FROM ({facts}) f)" for k in _FACT_KEYS)
    op.execute(
        "DELETE FROM app.review_items WHERE"
        f" payload->>'note_id' IN (SELECT id::text FROM ({notes}) n) OR {keys}"
    )
    op.execute(
        "UPDATE app.facts SET temporal_token_id = NULL WHERE temporal_token_id IN"
        f" (SELECT id FROM app.temporal_tokens WHERE note_id IN ({notes}))"
        f" AND note_id NOT IN ({notes})"
    )
    op.execute(f"DELETE FROM app.facts WHERE note_id IN ({notes})")
    op.execute(f"DELETE FROM app.temporal_tokens WHERE note_id IN ({notes})")
    op.execute(f"DELETE FROM app.entity_mentions WHERE note_id IN ({notes})")
    op.execute(f"DELETE FROM app.note_analysis WHERE note_id IN ({notes})")
    op.execute(f"DELETE FROM app.chunks WHERE note_id IN ({notes})")


def _move(domain: str) -> None:
    """The tracker notes and every row keyed to them into `domain`, set to re-ingest there.
    A held meal stays held: it is ingested once approved, in whatever domain it is then."""
    src = "health" if domain == "general" else "general"
    notes = _notes(src)
    _rederive(notes)
    for table in _PARENTS:
        op.execute(
            f"UPDATE app.{table} SET domain_code = '{domain}' WHERE domain_code = '{src}'"  # noqa: S608
        )
    op.execute(
        f"UPDATE app.attachment_extracts SET domain_code = '{domain}' WHERE attachment_id IN"
        f" (SELECT id FROM app.attachments WHERE note_id IN ({notes}))"
    )
    for table in ("attachments", "note_clarifications", "wiki_source_exclusions"):
        op.execute(
            f"UPDATE app.{table} SET domain_code = '{domain}' WHERE note_id IN ({notes})"  # noqa: S608
        )
    # A queued job runs narrowed to the domain it was stamped with: an estimate to its
    # meal's, a note's ingest to its note's. Re-stamped, or it would wake to find nothing.
    op.execute(
        f"UPDATE app.jobs SET domain_code = '{domain}' WHERE status = 'queued' AND ("  # noqa: S608
        f"(kind = 'food_estimate' AND domain_code = '{src}')"
        f" OR payload->>'note_id' IN (SELECT id::text FROM ({notes}) n))"
    )
    op.execute(
        f"""
        UPDATE app.notes SET domain_code = '{domain}',
            ingest_state = CASE WHEN ingest_state = 'held' THEN 'held' ELSE 'pending' END
        WHERE id IN ({notes})
        """
    )


def upgrade() -> None:
    _refuse_medical(op.get_bind(), _notes("health"))
    for table in _TRACKER:
        op.execute(f"ALTER TABLE app.{table} ALTER COLUMN domain_code SET DEFAULT 'general'")
    _move("general")

    _domain = "domain_code text NOT NULL DEFAULT 'general' REFERENCES app.domains(code)"
    op.execute(
        f"""
        CREATE TABLE app.sleep_sessions (
            id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            hc_id       text NOT NULL CHECK (btrim(hc_id) <> '' AND length(hc_id) <= 200),
            night       date NOT NULL,
            start_at    timestamptz NOT NULL,
            end_at      timestamptz NOT NULL CHECK (end_at > start_at),
            asleep_min  integer NOT NULL DEFAULT 0 CHECK (asleep_min BETWEEN 0 AND 1440),
            awake_min   integer NOT NULL DEFAULT 0 CHECK (awake_min BETWEEN 0 AND 1440),
            light_min   integer NOT NULL DEFAULT 0 CHECK (light_min BETWEEN 0 AND 1440),
            deep_min    integer NOT NULL DEFAULT 0 CHECK (deep_min BETWEEN 0 AND 1440),
            rem_min     integer NOT NULL DEFAULT 0 CHECK (rem_min BETWEEN 0 AND 1440),
            stages      jsonb NOT NULL DEFAULT '[]'::jsonb,
            source      text NOT NULL DEFAULT 'health_connect',
            {_domain},
            created_at  timestamptz NOT NULL DEFAULT now(),
            updated_at  timestamptz NOT NULL DEFAULT now(),
            UNIQUE (domain_code, hc_id)
        )
        """
    )
    op.execute("CREATE INDEX sleep_sessions_night_idx ON app.sleep_sessions (night)")
    _bpm = "integer CHECK ({c} BETWEEN 20 AND 250)"
    op.execute(
        f"""
        CREATE TABLE app.heart_daily (
            id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            day         date NOT NULL,
            resting_bpm {_bpm.format(c="resting_bpm")},
            min_bpm     {_bpm.format(c="min_bpm")},
            avg_bpm     {_bpm.format(c="avg_bpm")},
            max_bpm     {_bpm.format(c="max_bpm")},
            source      text NOT NULL DEFAULT 'health_connect',
            {_domain},
            created_at  timestamptz NOT NULL DEFAULT now(),
            updated_at  timestamptz NOT NULL DEFAULT now(),
            UNIQUE (domain_code, day)
        )
        """
    )
    _fence("sleep_sessions")
    _fence("heart_daily")


def downgrade() -> None:
    op.execute("DROP TABLE app.heart_daily")
    op.execute("DROP TABLE app.sleep_sessions")
    for table in _TRACKER:
        op.execute(f"ALTER TABLE app.{table} ALTER COLUMN domain_code SET DEFAULT 'health'")
    _move("health")
