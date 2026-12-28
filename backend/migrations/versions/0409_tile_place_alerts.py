"""Tiles as the "who" of an arrive/leave task (docs/plans/TILE_TRACKERS_PLAN.md T6).

The owner, 2026-12-27: "build it into the watchers and then make sure when tiles are implemented
that we can use those as sources too". An `on_place` task (0407) fires on the owner's own
phone crossing a saved place; `place_tile_uuid` points it at one of their Tiles instead.

`app.tile_place_state` is each Tile's inside/outside per saved place, the Tile's version of
`geofence_state`. A crossing it decides is a `location.tile_transition` event, a type of its
own so the phone's dwell history (which reads `location.geofence_transition` per device)
never sees a Tile as a device. Location data, so the location firewall, as `tile_sightings`.

Revision ID: 0409
Revises: 0408
Create Date: 2026-12-27
"""

from alembic import op

revision = "0409"
down_revision = "0408"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.tile_place_state (
            tile_uuid text NOT NULL CHECK (length(tile_uuid) BETWEEN 1 AND 64),
            place_geofence_id uuid NOT NULL REFERENCES app.place_geofence(id) ON DELETE CASCADE,
            domain_code text NOT NULL DEFAULT 'location' REFERENCES app.domains(code),
            state text NOT NULL CHECK (state IN ('inside', 'outside')),
            last_in_at timestamptz,
            since timestamptz NOT NULL,
            PRIMARY KEY (tile_uuid, place_geofence_id)
        )
        """
    )
    op.execute("ALTER TABLE app.tile_place_state ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.tile_place_state FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tile_place_state_access ON app.tile_place_state
        USING (app.has_domain_scope(domain_code) AND app.is_full_owner())
        WITH CHECK (app.has_domain_scope(domain_code) AND app.is_full_owner())
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.tile_place_state TO jbrain_app")
    op.execute(
        """
        ALTER TABLE app.tasks ADD COLUMN place_tile_uuid text
            CHECK (place_tile_uuid IS NULL OR length(place_tile_uuid) BETWEEN 1 AND 64)
        """
    )
    # The crossings carry where a Tile went, so they keep the Tile firewall as the table does:
    # app.events' own policy admits any session holding the location scope, a narrowed agent's
    # included, and this narrows that to a full owner (the system emitter and dispatcher are).
    op.execute(
        """
        CREATE POLICY events_tile_full_owner ON app.events AS RESTRICTIVE
        USING (type <> 'location.tile_transition' OR app.is_full_owner())
        WITH CHECK (type <> 'location.tile_transition' OR app.is_full_owner())
        """
    )
    # As 0407's index for the phone's crossings: each tick reads past each Tile task's cursor.
    op.execute(
        """
        CREATE INDEX events_tile_place_idx ON app.events (occurred_at DESC)
        WHERE type = 'location.tile_transition'
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS app.events_tile_place_idx")
    op.execute("DROP POLICY IF EXISTS events_tile_full_owner ON app.events")
    op.execute("ALTER TABLE app.tasks DROP COLUMN place_tile_uuid")
    op.execute("DROP TABLE app.tile_place_state")
