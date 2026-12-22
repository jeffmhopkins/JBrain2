"""LAN cameras: motion zones, detection settings and motion events.

docs/plans/LAN_CAMERAS_PLAN.md W3b. `camera_id` is the server-issued id in the cameras
settings row (0353): text, with no foreign key.

- `app.camera_motion_settings`: one row per camera, its detection settings as JSON (the
  model is `jbrain.cameras.motion_rules.DetectionSettings`, so a change to what the settings
  say needs no migration) and the sha-256 of its motion webhook's token, never the token.
- `app.camera_zones`: watch and ignore polygons in percent of the picture, each tied to the
  saved view it was drawn on (they go with it), with its rule as JSON (`WatchRule` or
  `IgnoreRule`).
- `app.camera_motion_events`: every motion the box looked at and what came of it: dropped
  (and why), logged, told the owner's phone, or woke jerv, with the zone, the classes, the
  still, and how the alert went.
- `app.camera_activity.actor` gains 'motion', for the camera sent back to its watch view.
- `app.agent_sessions.origin` gains 'camera_alert', the Camera alerts chat the box opens
  itself: a chat nobody typed into first, so tools that need the owner present refuse it.

Owner-only, and refused to jmolt, like 0354's tables.

Revision ID: 0358
Revises: 0357
Create Date: 2026-12-22
"""

from alembic import op

revision = "0358"
down_revision = "0357"
branch_labels = None
depends_on = None

TABLES = ("camera_motion_settings", "camera_zones", "camera_motion_events")


def _owner_only(table: str) -> None:
    op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE app.{table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY {table}_owner ON app.{table}"
        " FOR ALL USING (app.is_owner()) WITH CHECK (app.is_owner())"
    )
    op.execute(
        f"CREATE POLICY {table}_deny_jmolt ON app.{table} AS RESTRICTIVE"
        " USING (app.auth_ctx() IS DISTINCT FROM 'jmolt')"
        " WITH CHECK (app.auth_ctx() IS DISTINCT FROM 'jmolt')"
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON app.{table} TO jbrain_app")


_BEFORE = "'panel', 'pwa', 'debug', 'tool_review', 'task'"
_WITH_ALERTS = _BEFORE + ", 'camera_alert'"


def _origins(allowed: str) -> None:
    op.execute("ALTER TABLE app.agent_sessions DROP CONSTRAINT agent_sessions_origin_check")
    op.execute(
        "ALTER TABLE app.agent_sessions ADD CONSTRAINT agent_sessions_origin_check"
        f" CHECK (origin IN ({allowed}))"
    )


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.camera_motion_settings (
            camera_id text PRIMARY KEY CHECK (length(camera_id) BETWEEN 1 AND 64),
            settings jsonb NOT NULL DEFAULT '{}'::jsonb,
            webhook_hash text CHECK (webhook_hash ~ '^[0-9a-f]{64}$'),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE TABLE app.camera_zones (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            camera_id text NOT NULL CHECK (length(camera_id) BETWEEN 1 AND 64),
            view_id uuid NOT NULL REFERENCES app.camera_views(id) ON DELETE CASCADE,
            name text NOT NULL CHECK (length(name) BETWEEN 1 AND 40),
            kind text NOT NULL CHECK (kind IN ('watch', 'ignore')),
            points jsonb NOT NULL CHECK (jsonb_typeof(points) = 'array'),
            rule jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX camera_zones_name_idx ON app.camera_zones (view_id, lower(name))"
    )
    op.execute("CREATE INDEX camera_zones_camera_idx ON app.camera_zones (camera_id)")
    op.execute(
        """
        CREATE TABLE app.camera_motion_events (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            camera_id text NOT NULL CHECK (length(camera_id) BETWEEN 1 AND 64),
            camera_name text NOT NULL DEFAULT '',
            source text NOT NULL CHECK (source IN ('webhook', 'stream')),
            outcome text NOT NULL CHECK (outcome IN ('dropped', 'logged', 'notify', 'wake')),
            reason text NOT NULL DEFAULT '' CHECK (length(reason) <= 40),
            zone_id uuid REFERENCES app.camera_zones(id) ON DELETE SET NULL,
            zone_name text,
            classes text[] NOT NULL DEFAULT '{}',
            confidence real,
            box jsonb,
            quiet boolean NOT NULL DEFAULT false,
            image_id uuid REFERENCES app.generated_images(id) ON DELETE SET NULL,
            alert_state text CHECK (
                alert_state IN ('pending', 'running', 'sent', 'quiet', 'failed', 'expired')
            ),
            alert_session_id uuid REFERENCES app.agent_sessions(id) ON DELETE SET NULL,
            alert_claimed_at timestamptz,
            jerv_said text NOT NULL DEFAULT '' CHECK (length(jerv_said) <= 1000),
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX camera_motion_events_camera_idx"
        " ON app.camera_motion_events (camera_id, created_at DESC, id DESC)"
    )
    op.execute(
        "CREATE INDEX camera_motion_events_at_idx ON app.camera_motion_events (created_at DESC)"
    )
    op.execute(
        "CREATE INDEX camera_motion_events_pending_idx ON app.camera_motion_events (created_at)"
        " WHERE alert_state IN ('pending', 'running')"
    )
    for table in TABLES:
        _owner_only(table)
    op.execute("ALTER TABLE app.camera_activity DROP CONSTRAINT camera_activity_actor_check")
    op.execute(
        "ALTER TABLE app.camera_activity ADD CONSTRAINT camera_activity_actor_check"
        " CHECK (actor IN ('jerv', 'task', 'owner', 'motion'))"
    )
    _origins(_WITH_ALERTS)
    # The activity list pages on (created_at, id), so two rows in one instant never split.
    op.execute("DROP INDEX app.camera_activity_camera_idx")
    op.execute(
        "CREATE INDEX camera_activity_camera_idx"
        " ON app.camera_activity (camera_id, created_at DESC, id DESC)"
    )


def downgrade() -> None:
    op.execute("UPDATE app.agent_sessions SET origin = NULL WHERE origin = 'camera_alert'")
    _origins(_BEFORE)
    op.execute("DROP INDEX app.camera_activity_camera_idx")
    op.execute(
        "CREATE INDEX camera_activity_camera_idx"
        " ON app.camera_activity (camera_id, created_at DESC)"
    )
    op.execute("DELETE FROM app.camera_activity WHERE actor = 'motion'")
    op.execute("ALTER TABLE app.camera_activity DROP CONSTRAINT camera_activity_actor_check")
    op.execute(
        "ALTER TABLE app.camera_activity ADD CONSTRAINT camera_activity_actor_check"
        " CHECK (actor IN ('jerv', 'task', 'owner'))"
    )
    op.execute("DROP TABLE app.camera_motion_events")
    op.execute("DROP TABLE app.camera_zones")
    op.execute("DROP TABLE app.camera_motion_settings")
