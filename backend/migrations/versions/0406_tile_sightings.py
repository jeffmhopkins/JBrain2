"""Where and when each of the owner's Tiles was heard (docs/plans/TILE_TRACKERS_PLAN.md T2).

`app.tile_sightings` holds one row per Tile per visit: a run of adverts heard by one source
(`box`, `phone`, or Tile's own `network`) at one place, extended while it keeps hearing the
Tile there and closed by a gap or a move. A widget or a watch reads a Tile's newest row; an
arrive or leave alert is a row opening or closing. Only the owner's own Tiles reach it (an
advert is matched against their keys before anything is written).

Location data, so the location firewall: only a full owner reads or writes it. No narrowed
session, an agent's included, sees a row; an agent reader is a later, deliberate change.

Revision ID: 0406
Revises: 0405
Create Date: 2026-12-27
"""

from alembic import op

revision = "0406"
down_revision = "0405"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.tile_sightings (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            domain_code text NOT NULL DEFAULT 'location' REFERENCES app.domains(code),
            tile_uuid text NOT NULL CHECK (length(tile_uuid) BETWEEN 1 AND 64),
            source text NOT NULL CHECK (source IN ('box', 'phone', 'network')),
            lat double precision CHECK (lat BETWEEN -90 AND 90),
            lon double precision CHECK (lon BETWEEN -180 AND 180),
            accuracy_m real CHECK (accuracy_m IS NULL OR accuracy_m >= 0),
            place_name text CHECK (place_name IS NULL OR length(place_name) <= 120),
            first_at timestamptz NOT NULL,
            last_at timestamptz NOT NULL,
            best_rssi smallint,
            last_rssi smallint,
            heard integer NOT NULL DEFAULT 1 CHECK (heard >= 1),
            CHECK (first_at <= last_at),
            CHECK ((lat IS NULL) = (lon IS NULL))
        )
        """
    )
    op.execute("CREATE INDEX tile_sightings_latest ON app.tile_sightings (tile_uuid, last_at DESC)")
    op.execute("ALTER TABLE app.tile_sightings ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.tile_sightings FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tile_sightings_access ON app.tile_sightings
        USING (app.has_domain_scope(domain_code) AND app.is_full_owner())
        WITH CHECK (app.has_domain_scope(domain_code) AND app.is_full_owner())
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.tile_sightings TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.tile_sightings")
