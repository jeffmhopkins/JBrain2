"""On-box music (docs/plans/MUSIC_GEN_PLAN.md): the `generated_music` table.

One immutable row per track the Music launcher renders with ACE-Step 1.5: the result blob and
the musical frame it was asked for, so a track can be rendered again. Owner-only with FORCE row
level security, the same firewall as `generated_images` (0078): tracks are the owner's
artifacts, never notes, never domain-scoped. No UPDATE grant: a row records what was rendered.

Revision ID: 0301
Revises: 0300
Create Date: 2026-12-13
"""

from alembic import op

revision = "0301"
down_revision = "0300"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.generated_music (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            blob_sha256 text NOT NULL,
            media_type text NOT NULL,
            model text NOT NULL,
            prompt text NOT NULL,
            duration_s double precision NOT NULL,
            bpm int NOT NULL,
            keyscale text NOT NULL,
            timesignature text NOT NULL,
            steps int NOT NULL,
            seed bigint NOT NULL,
            render_seconds double precision NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX generated_music_created_idx ON app.generated_music (created_at DESC)")
    op.execute("ALTER TABLE app.generated_music ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.generated_music FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY generated_music_owner ON app.generated_music
        USING (app.is_owner()) WITH CHECK (app.is_owner())
        """
    )
    op.execute("GRANT SELECT, INSERT, DELETE ON app.generated_music TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS app.generated_music")
