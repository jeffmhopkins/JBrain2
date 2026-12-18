"""A track's stems on `generated_music` (docs/plans/YUE2_MUSIC_PLAN.md §6b, Y5).

`stems` maps each of vocals, drums, bass and other to its blobs: `flac`, the lossless stem a
mix subtracts from the take, and `mp3`, the one the song page plays in its live mix. NULL until
the owner (or jerv's `edit_music remove`) splits the track; a mix is a new row, so the take's
own audio never changes. The column joins the column-level UPDATE grant beside the lyric
check's (0313), and the table's owner-only FORCE RLS policy (0301) covers it.

Revision ID: 0327
Revises: 0326
Create Date: 2026-12-18
"""

from alembic import op

revision = "0327"
down_revision = "0326"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.generated_music ADD COLUMN stems jsonb")
    op.execute("GRANT UPDATE (stems) ON app.generated_music TO jbrain_app")


def downgrade() -> None:
    op.execute("REVOKE UPDATE (stems) ON app.generated_music FROM jbrain_app")
    op.execute("ALTER TABLE app.generated_music DROP COLUMN stems")
