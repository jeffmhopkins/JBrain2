"""The Minecraft bot's time-lapses: each goal's frames and its video.

docs/plans/MINECRAFT_BOT_PLAN.md §B3. A recorded goal keeps a chase-camera frame every few
seconds and after each verb, and when it ends the frames are stitched into one MP4. The
pictures are blobs in their own storage namespace (`minecraft-media`, jbrain.minecraft
.timelapse); a row here says which run, which frame or video, its digest and size. A run's
rows go with it (ON DELETE CASCADE), and the sweep keeps the newest goals' only.

Owner-only RLS, like app.runs itself: the bot plays a test world and its pictures hold no
domain data.

Revision ID: 0427
Revises: 0426
Create Date: 2026-12-29
"""

from alembic import op

revision = "0427"
down_revision = "0426"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.bot_media (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            run_id uuid NOT NULL REFERENCES app.runs(id) ON DELETE CASCADE,
            kind text NOT NULL CHECK (kind IN ('frame', 'video')),
            n integer NOT NULL CHECK (n >= 0),
            sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
            bytes integer NOT NULL CHECK (bytes >= 0),
            at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (run_id, kind, n)
        )
        """
    )
    # A blob's delete asks whether any other row still names it.
    op.execute("CREATE INDEX bot_media_sha_idx ON app.bot_media (sha256)")
    op.execute("ALTER TABLE app.bot_media ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.bot_media FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY bot_media_owner ON app.bot_media
        USING (app.is_owner()) WITH CHECK (app.is_owner())
        """
    )
    op.execute("GRANT SELECT, INSERT, DELETE ON app.bot_media TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.bot_media")
