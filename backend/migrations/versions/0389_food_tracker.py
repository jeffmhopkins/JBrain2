"""The food and weight tracker's four tables (docs/plans/FOOD_TRACKER_PLAN.md §3).

Every meal and weigh-in is a health note; these rows are what the tracker reads off
it. They are annotations on the note, not graph facts: a graph rebuild leaves them
alone and a note delete purges them explicitly (`analysis/purge.py`), because notes
soft-delete and the `source_note_id` cascades below never fire on that path.

Each table carries its own `domain_code` and the lab_results RLS block (0116):
ENABLE + FORCE, one `has_domain_scope` policy for USING and WITH CHECK, and DELETE
in the grant because owner fixes remove lines and usuals. `food_items` duplicates its
meal's domain rather than joining for it, so the policy stays a column test; the
composite key onto `(id, domain_code)` holds the copy equal to its meal's, so a line can
never sit in a scope its meal is not in, and a meal's domain move carries its lines by
ON UPDATE CASCADE. Usuals are keyed per domain: they are the owner's health data and a
lookup from one domain must never match, or create, another's.

Revision ID: 0389
Revises: 0388
Create Date: 2026-12-26
"""

from alembic import op

revision = "0389"
down_revision = "0388"
branch_labels = None
depends_on = None

_TABLES = ("food_items", "food_meals", "food_usuals", "weight_entries")

_DOMAIN = "domain_code text NOT NULL DEFAULT 'health' REFERENCES app.domains(code)"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE app.food_usuals (
            id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            name        text NOT NULL CHECK (btrim(name) <> ''),
            grams       double precision NOT NULL DEFAULT 0,
            kcal        double precision NOT NULL DEFAULT 0,
            protein_g   double precision NOT NULL DEFAULT 0,
            carbs_g     double precision NOT NULL DEFAULT 0,
            fat_g       double precision NOT NULL DEFAULT 0,
            times_used  integer NOT NULL DEFAULT 0,
            {_DOMAIN},
            created_at  timestamptz NOT NULL DEFAULT now(),
            updated_at  timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX food_usuals_name_idx ON app.food_usuals (domain_code, lower(name))"
    )
    op.execute(
        f"""
        CREATE TABLE app.food_meals (
            id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            source_note_id      uuid NOT NULL UNIQUE
                REFERENCES app.notes(id) ON DELETE CASCADE,
            photo_attachment_id uuid REFERENCES app.attachments(id) ON DELETE SET NULL,
            eaten_at            timestamptz NOT NULL,
            tz_offset_minutes   integer NOT NULL DEFAULT 0,
            meal_label          text NOT NULL
                CHECK (meal_label IN ('breakfast', 'lunch', 'dinner', 'snack')),
            note_text           text,
            status              text NOT NULL DEFAULT 'estimating'
                CHECK (status IN ('estimating', 'ready', 'failed')),
            kcal                double precision NOT NULL DEFAULT 0,
            protein_g           double precision NOT NULL DEFAULT 0,
            carbs_g             double precision NOT NULL DEFAULT 0,
            fat_g               double precision NOT NULL DEFAULT 0,
            model               text,
            {_DOMAIN},
            created_at          timestamptz NOT NULL DEFAULT now(),
            updated_at          timestamptz NOT NULL DEFAULT now(),
            UNIQUE (id, domain_code)
        )
        """
    )
    op.execute("CREATE INDEX food_meals_eaten_idx ON app.food_meals (eaten_at)")
    op.execute(
        f"""
        CREATE TABLE app.food_items (
            id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            meal_id     uuid NOT NULL,
            position    integer NOT NULL DEFAULT 0,
            name        text NOT NULL CHECK (btrim(name) <> ''),
            grams       double precision NOT NULL DEFAULT 0,
            kcal        double precision NOT NULL DEFAULT 0,
            protein_g   double precision NOT NULL DEFAULT 0,
            carbs_g     double precision NOT NULL DEFAULT 0,
            fat_g       double precision NOT NULL DEFAULT 0,
            source      text NOT NULL CHECK (source IN ('model', 'usual', 'owner')),
            usual_id    uuid REFERENCES app.food_usuals(id) ON DELETE SET NULL,
            {_DOMAIN},
            created_at  timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (meal_id, domain_code) REFERENCES app.food_meals (id, domain_code)
                ON UPDATE CASCADE ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE INDEX food_items_meal_idx ON app.food_items (meal_id, position)")
    op.execute(
        f"""
        CREATE TABLE app.weight_entries (
            id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            source_note_id    uuid NOT NULL UNIQUE REFERENCES app.notes(id) ON DELETE CASCADE,
            measured_at       timestamptz NOT NULL,
            value             numeric(7, 2) NOT NULL CHECK (value BETWEEN 20 AND 1000),
            unit              text NOT NULL CHECK (unit IN ('lb', 'kg')),
            {_DOMAIN},
            created_at        timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX weight_entries_measured_idx ON app.weight_entries (measured_at)")
    for table in _TABLES:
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


def downgrade() -> None:
    for table in _TABLES:
        op.execute(f"DROP TABLE app.{table}")
