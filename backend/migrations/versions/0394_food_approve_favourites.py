"""Approve before log, and favourites (docs/plans/FOOD_TRACKER_PLAN.md F4).

A meal photo or typed meal is no longer logged the moment it lands: it waits for the owner's
approval, and until then its note must not reach search, integration or the wiki. So:

- `notes.ingest_state` gains `held`. The ingest sweep and the note.created dispatcher only
  ever act on `pending`, so a held note is skipped by both; the ingest handler refuses one
  too, for a job queued by any other path. Approval flips it to `pending`.
- `food_meals.approved_at`: NULL while the meal waits. Every meal already on the log was
  logged under F1's rules (saved at once), so each is backfilled with its `created_at`.
- `food_favourites` and `food_favourite_items`: a whole named meal to log again in one tap.
  No note stands behind a favourite (it is a shortcut, like a usual); logging one makes an
  ordinary meal note. Fenced like 0390's tables: own `domain_code`, ENABLE + FORCE RLS, one
  `has_domain_scope` policy, and the items' composite key onto `(id, domain_code)` holding a
  line in its favourite's domain.

Revision ID: 0394
Revises: 0393
Create Date: 2026-12-27
"""

from alembic import op

revision = "0394"
down_revision = "0393"
branch_labels = None
depends_on = None

_DOMAIN = "domain_code text NOT NULL DEFAULT 'health' REFERENCES app.domains(code)"
_STATES = "'pending', 'processing', 'indexed', 'failed'"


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


def upgrade() -> None:
    op.execute("ALTER TABLE app.notes DROP CONSTRAINT notes_ingest_state_check")
    op.execute(
        "ALTER TABLE app.notes ADD CONSTRAINT notes_ingest_state_check"
        f" CHECK (ingest_state IN ({_STATES}, 'held'))"
    )
    op.execute("ALTER TABLE app.food_meals ADD COLUMN approved_at timestamptz")
    op.execute("UPDATE app.food_meals SET approved_at = created_at")
    op.execute(
        f"""
        CREATE TABLE app.food_favourites (
            id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            name         text NOT NULL CHECK (btrim(name) <> '' AND length(name) <= 80),
            times_used   integer NOT NULL DEFAULT 0,
            last_used_at timestamptz,
            {_DOMAIN},
            created_at   timestamptz NOT NULL DEFAULT now(),
            UNIQUE (id, domain_code)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX food_favourites_name_idx"
        " ON app.food_favourites (domain_code, lower(name))"
    )
    op.execute(
        f"""
        CREATE TABLE app.food_favourite_items (
            id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            favourite_id uuid NOT NULL,
            position     integer NOT NULL DEFAULT 0,
            name         text NOT NULL CHECK (btrim(name) <> ''),
            grams        double precision NOT NULL DEFAULT 0,
            kcal         double precision NOT NULL DEFAULT 0,
            protein_g    double precision NOT NULL DEFAULT 0,
            carbs_g      double precision NOT NULL DEFAULT 0,
            fat_g        double precision NOT NULL DEFAULT 0,
            {_DOMAIN},
            FOREIGN KEY (favourite_id, domain_code)
                REFERENCES app.food_favourites (id, domain_code)
                ON UPDATE CASCADE ON DELETE CASCADE
        )
        """
    )
    op.execute(
        "CREATE INDEX food_favourite_items_fav_idx ON app.food_favourite_items (favourite_id)"
    )
    _fence("food_favourites")
    _fence("food_favourite_items")


def downgrade() -> None:
    op.execute("DROP TABLE app.food_favourite_items")
    op.execute("DROP TABLE app.food_favourites")
    # A held note is a meal still waiting; back under F1 every meal is logged, so it ingests.
    op.execute("UPDATE app.notes SET ingest_state = 'pending' WHERE ingest_state = 'held'")
    op.execute("ALTER TABLE app.food_meals DROP COLUMN approved_at")
    op.execute("ALTER TABLE app.notes DROP CONSTRAINT notes_ingest_state_check")
    op.execute(
        "ALTER TABLE app.notes ADD CONSTRAINT notes_ingest_state_check"
        f" CHECK (ingest_state IN ({_STATES}))"
    )
