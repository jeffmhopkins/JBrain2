"""LAN cameras: package drop-offs at a camera's door.

docs/plans/LAN_CAMERAS_PLAN.md W3g. One row per visit to a camera's door view: opened when a
person is first seen there, with the still from before they came; then the still from after
they left, where the door area changed, jerv's look at the pair, and, for a package, the
alert and its follow-ups (still out after some hours, taken). What a camera does is in its
detection settings (`DetectionSettings.packages`, JSON in 0362's table), so no settings
column is added.

- `state`: `visit` (someone is there), `pending` / `running` (jerv's look), `left` (a
  package, told), `taken`, `none` (nothing left, or jerv saw no package), `skipped` (no
  comparison could be made; `reason` says why), `failed` (jerv's look never answered).
- `app.agent_sessions.origin` is unchanged: jerv's look runs in the Camera alerts chat.

Owner-only, and refused to jmolt, like 0362's tables.

Revision ID: 0371
Revises: 0370
Create Date: 2026-12-23
"""

from alembic import op

revision = "0371"
down_revision = "0370"
branch_labels = None
depends_on = None

STATES = ("visit", "pending", "running", "left", "taken", "none", "skipped", "failed")


def upgrade() -> None:
    states = ", ".join(f"'{s}'" for s in STATES)
    op.execute(
        f"""
        CREATE TABLE app.camera_packages (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            camera_id text NOT NULL CHECK (length(camera_id) BETWEEN 1 AND 64),
            camera_name text NOT NULL DEFAULT '',
            view_id uuid REFERENCES app.camera_views(id) ON DELETE SET NULL,
            state text NOT NULL CHECK (state IN ({states})),
            reason text NOT NULL DEFAULT '' CHECK (length(reason) <= 40),
            before_image_id uuid REFERENCES app.generated_images(id) ON DELETE SET NULL,
            after_image_id uuid REFERENCES app.generated_images(id) ON DELETE SET NULL,
            box jsonb,
            started_at timestamptz NOT NULL DEFAULT now(),
            last_seen_at timestamptz NOT NULL DEFAULT now(),
            checked_at timestamptz,
            claimed_at timestamptz,
            told_at timestamptz,
            reminded_at timestamptz,
            looked_at timestamptz,
            closed_at timestamptz,
            alert_session_id uuid REFERENCES app.agent_sessions(id) ON DELETE SET NULL,
            jerv_said text NOT NULL DEFAULT '' CHECK (length(jerv_said) <= 1000),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX camera_packages_camera_idx"
        " ON app.camera_packages (camera_id, created_at DESC, id DESC)"
    )
    op.execute(
        "CREATE INDEX camera_packages_open_idx ON app.camera_packages (created_at)"
        " WHERE state IN ('visit', 'pending', 'running', 'left')"
    )
    # At most one open visit per camera: a second sighting extends it.
    op.execute(
        "CREATE UNIQUE INDEX camera_packages_one_visit_idx ON app.camera_packages (camera_id)"
        " WHERE state = 'visit'"
    )
    op.execute("ALTER TABLE app.camera_packages ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.camera_packages FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY camera_packages_owner ON app.camera_packages"
        " FOR ALL USING (app.is_owner()) WITH CHECK (app.is_owner())"
    )
    op.execute(
        "CREATE POLICY camera_packages_deny_jmolt ON app.camera_packages AS RESTRICTIVE"
        " USING (app.auth_ctx() IS DISTINCT FROM 'jmolt')"
        " WITH CHECK (app.auth_ctx() IS DISTINCT FROM 'jmolt')"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.camera_packages TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.camera_packages")
