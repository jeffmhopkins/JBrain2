"""`panel_battery` — each panel's battery level over time, one row per report that had one.

`endpoint_status` is a snapshot on purpose (0210), and its docstring said a history would be a
different feature with its own retention question. This is that feature: the owner asked for
the level to be plotted over time beside the box's own vitals, and a snapshot cannot draw a
line. The level rides the same telemetry report every fifteen minutes, so a row per report is
about a hundred a day per panel; `RETENTION_DAYS` in the route trims a panel's own old rows as
it writes, so the table holds a bounded window without a sweeper.

A row only for a report that carried a reading. A panel with no cell fitted, or firmware too
old to say, writes nothing, so "no rows" means the box never heard a level rather than a level
of zero.

The policies are 0210's: a panel writes and trims its own rows and no sibling's, the owner
reads all of them.

Revision ID: 0387
Revises: 0386
Create Date: 2026-12-25
"""

from alembic import op

revision = "0387"
down_revision = "0386"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.panel_battery (
            principal_id uuid NOT NULL REFERENCES app.principals(id) ON DELETE CASCADE,
            at timestamptz NOT NULL DEFAULT now(),
            pct smallint NOT NULL CHECK (pct BETWEEN 0 AND 100),
            charging boolean NOT NULL DEFAULT false,
            PRIMARY KEY (principal_id, at)
        )
        """
    )
    op.execute("ALTER TABLE app.panel_battery ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.panel_battery FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY panel_battery_owner ON app.panel_battery
        USING (app.is_owner()) WITH CHECK (app.is_owner())
        """
    )
    op.execute(
        """
        CREATE POLICY panel_battery_own ON app.panel_battery
        USING (
            current_setting('app.principal_kind', true) = 'device_key'
            AND principal_id::text = current_setting('app.principal_id', true)
        )
        WITH CHECK (
            current_setting('app.principal_kind', true) = 'device_key'
            AND principal_id::text = current_setting('app.principal_id', true)
        )
        """
    )
    op.execute("GRANT SELECT, INSERT, DELETE ON app.panel_battery TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.panel_battery")
