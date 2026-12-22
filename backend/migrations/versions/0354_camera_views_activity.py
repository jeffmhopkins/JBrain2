"""LAN cameras: saved views, an activity log, and a camera id on each camera still.

docs/plans/LAN_CAMERAS_PLAN.md W3a. The owner's cameras live in one secret settings row
(0353), so `camera_id` here is that row's server-issued id: text, with no foreign key.

- `app.camera_views`: a name and a pan/tilt (percent of travel) per camera, so jerv and the
  PWA can say "the gate" instead of numbers. At most one view per camera is its watch view,
  the one motion zones will be drawn against.
- `app.camera_activity`: every look and move, by jerv in a chat, by a scheduled task, or by
  the owner in the PWA, with where it pointed before and after and the still it took. The
  camera's name is copied in, so the history still reads once a camera is removed; the chat,
  task and still links fall to NULL when those go.
- `app.generated_images.camera_id`: which camera a still came from, as a link rather than
  only the prompt's text.

Owner-only, and refused to jmolt (it runs as the owner, 0178, and has no business with what
the house cameras see).

Revision ID: 0355
Revises: 0354
Create Date: 2026-12-22
"""

from alembic import op

revision = "0355"
down_revision = "0354"
branch_labels = None
depends_on = None

TABLES = ("camera_views", "camera_activity")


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


def upgrade() -> None:
    op.execute("ALTER TABLE app.generated_images ADD COLUMN camera_id text")
    op.execute(
        """
        CREATE TABLE app.camera_views (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            camera_id text NOT NULL CHECK (length(camera_id) BETWEEN 1 AND 64),
            name text NOT NULL CHECK (length(name) BETWEEN 1 AND 40),
            pan_pct real NOT NULL CHECK (pan_pct BETWEEN 0 AND 100),
            tilt_pct real NOT NULL CHECK (tilt_pct BETWEEN 0 AND 100),
            is_watch boolean NOT NULL DEFAULT false,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX camera_views_name_idx ON app.camera_views (camera_id, lower(name))"
    )
    op.execute(
        "CREATE UNIQUE INDEX camera_views_watch_idx ON app.camera_views (camera_id) WHERE is_watch"
    )
    op.execute(
        """
        CREATE TABLE app.camera_activity (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            camera_id text NOT NULL CHECK (length(camera_id) BETWEEN 1 AND 64),
            camera_name text NOT NULL DEFAULT '',
            kind text NOT NULL CHECK (kind IN ('look', 'move')),
            action text NOT NULL DEFAULT '',
            actor text NOT NULL CHECK (actor IN ('jerv', 'task', 'owner')),
            session_id uuid REFERENCES app.agent_sessions(id) ON DELETE SET NULL,
            task_id uuid REFERENCES app.tasks(id) ON DELETE SET NULL,
            from_pan real,
            from_tilt real,
            to_pan real,
            to_tilt real,
            view_name text,
            image_id uuid REFERENCES app.generated_images(id) ON DELETE SET NULL,
            ok boolean NOT NULL DEFAULT true,
            detail text NOT NULL DEFAULT '' CHECK (length(detail) <= 500),
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX camera_activity_at_idx ON app.camera_activity (created_at DESC)")
    op.execute(
        "CREATE INDEX camera_activity_camera_idx"
        " ON app.camera_activity (camera_id, created_at DESC)"
    )
    for table in TABLES:
        _owner_only(table)


def downgrade() -> None:
    op.execute("DROP TABLE app.camera_activity")
    op.execute("DROP TABLE app.camera_views")
    op.execute("ALTER TABLE app.generated_images DROP COLUMN camera_id")
