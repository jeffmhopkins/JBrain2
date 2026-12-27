"""Calories burned per local day, from Android Health Connect (FOOD_TRACKER_PLAN.md F3).

The phone app reads the day totals the owner's watch writes there (Google Health's
TotalCaloriesBurnedRecord) and the PWA sends them to `PUT /api/food/burned`. They are
device telemetry, not something the owner said, so unlike the tracker's other tables no
note stands behind a row: a day's figure is replaced on every sync and `DELETE
/api/food/burned` clears the lot.

Fenced like the other food tables (0390): its own `domain_code`, ENABLE + FORCE RLS, one
`has_domain_scope` policy for USING and WITH CHECK. One row per domain and day, which is
what the upsert keys on.

Revision ID: 0393
Revises: 0392
Create Date: 2026-12-26
"""

from alembic import op

revision = "0393"
down_revision = "0392"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.energy_burned (
            id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            day         date NOT NULL,
            kcal        numeric(7, 1) NOT NULL CHECK (kcal BETWEEN 0 AND 20000),
            source      text NOT NULL DEFAULT 'health_connect',
            domain_code text NOT NULL DEFAULT 'health' REFERENCES app.domains(code),
            created_at  timestamptz NOT NULL DEFAULT now(),
            updated_at  timestamptz NOT NULL DEFAULT now(),
            UNIQUE (domain_code, day)
        )
        """
    )
    op.execute("ALTER TABLE app.energy_burned ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.energy_burned FORCE  ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY energy_burned_domain ON app.energy_burned
        USING (app.has_domain_scope(domain_code))
        WITH CHECK (app.has_domain_scope(domain_code))
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.energy_burned TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.energy_burned")
