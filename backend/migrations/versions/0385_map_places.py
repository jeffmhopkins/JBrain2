"""Open map places kept on the box, one US state at a time (jbrain/mapplaces).

Asked where they stopped midday, Brain could only name a saved place or the nearest town, so
it asked the owner instead (2026-12-25). The owner wanted a local copy of the map's shops and
addresses rather than sending each stop off the box. `map_places` holds one state's slice of
Overture Maps places (name, kind, street address, point); `map_regions` is which states are on
the box and how their last download went.

Public map data, not domain data, and only the owner downloads or reads it: owner-only RLS,
like app.external_calls.

Revision ID: 0385
Revises: 0384
Create Date: 2026-12-25
"""

from alembic import op

revision = "0385"
down_revision = "0384"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.map_regions (
            code text PRIMARY KEY,
            name text NOT NULL,
            status text NOT NULL CHECK (status IN ('loading', 'ready', 'failed')),
            release text NOT NULL DEFAULT '',
            place_count integer NOT NULL DEFAULT 0,
            error text NOT NULL DEFAULT '',
            started_at timestamptz NOT NULL DEFAULT now(),
            finished_at timestamptz
        )
        """
    )
    op.execute(
        """
        CREATE TABLE app.map_places (
            region text NOT NULL,
            id text NOT NULL,
            name text NOT NULL,
            kind text NOT NULL DEFAULT '',
            street text NOT NULL DEFAULT '',
            city text NOT NULL DEFAULT '',
            postcode text NOT NULL DEFAULT '',
            confidence real NOT NULL DEFAULT 0,
            geog geography(Point, 4326) NOT NULL,
            PRIMARY KEY (region, id)
        )
        """
    )
    # The one read is "what is within a few tens of metres of this stay".
    op.execute("CREATE INDEX map_places_geog_idx ON app.map_places USING gist (geog)")
    for table in ("map_regions", "map_places"):
        op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE app.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_owner ON app.{table}"
            " USING (app.is_owner()) WITH CHECK (app.is_owner())"
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON app.{table} TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.map_places")
    op.execute("DROP TABLE app.map_regions")
