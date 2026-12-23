"""Door talk: each conversation at an outdoor camera, its transcript and its audio.

docs/plans/DOOR_TALK_PLAN.md §8. The owner chose "transcripts plus audio of door talks": a
row per conversation, its lines in order (who spoke and what), a short summary, and one WAV
of both sides (`audio_sha256`, a blob). Kept for its camera's motion retention period
(`cameras/retention.py`). `camera_id` is the camera row's server-issued id, text with no
foreign key, as in 0355; the motion event that started it falls to NULL when it goes.

Owner-only, and refused to jmolt, like the rest of what the cameras keep.

Revision ID: 0364
Revises: 0363
Create Date: 2026-12-23
"""

from alembic import op

revision = "0364"
down_revision = "0363"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.door_talks (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            camera_id text NOT NULL CHECK (length(camera_id) BETWEEN 1 AND 64),
            camera_name text NOT NULL DEFAULT '',
            event_id uuid REFERENCES app.camera_motion_events(id) ON DELETE SET NULL,
            started_by text NOT NULL CHECK (started_by IN ('owner', 'motion', 'sound')),
            state text NOT NULL DEFAULT 'live' CHECK (state IN ('live', 'ended')),
            end_reason text NOT NULL DEFAULT '' CHECK (length(end_reason) <= 40),
            lines jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(lines) = 'array'),
            summary text NOT NULL DEFAULT '' CHECK (length(summary) <= 500),
            taken_over boolean NOT NULL DEFAULT false,
            audio_sha256 text CHECK (audio_sha256 ~ '^[0-9a-f]{64}$'),
            audio_s real,
            created_at timestamptz NOT NULL DEFAULT now(),
            ended_at timestamptz
        )
        """
    )
    op.execute("CREATE INDEX door_talks_camera_idx ON app.door_talks (camera_id, created_at DESC)")
    op.execute("CREATE INDEX door_talks_at_idx ON app.door_talks (created_at DESC)")
    op.execute("ALTER TABLE app.door_talks ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.door_talks FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY door_talks_owner ON app.door_talks"
        " FOR ALL USING (app.is_owner()) WITH CHECK (app.is_owner())"
    )
    op.execute(
        "CREATE POLICY door_talks_deny_jmolt ON app.door_talks AS RESTRICTIVE"
        " USING (app.auth_ctx() IS DISTINCT FROM 'jmolt')"
        " WITH CHECK (app.auth_ctx() IS DISTINCT FROM 'jmolt')"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.door_talks TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.door_talks")
