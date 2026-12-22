"""A rendered video's measured sound: loudness, true peak and notes against the mix's target.

The build-time mix (`video.mix`) aims every video at one loudness under a true-peak ceiling;
after the render the api reads the finished file back with the same EBU R128 meter and keeps
the result here, so the card and Jerv's `video_status` can say "loud at 1:42". NULL before
the render ends, for a silent video, or when the reading failed.

A render-outcome column, so it joins the column-level UPDATE grant 0309 gave the outcome. The
table's owner-only policy is row-level and covers it unchanged.

Revision ID: 0339
Revises: 0338
Create Date: 2026-12-21
"""

from alembic import op

revision = "0339"
down_revision = "0338"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.generated_videos ADD COLUMN audio_check jsonb")
    op.execute("GRANT UPDATE (audio_check) ON app.generated_videos TO jbrain_app")


def downgrade() -> None:
    op.execute("REVOKE UPDATE (audio_check) ON app.generated_videos FROM jbrain_app")
    op.execute("ALTER TABLE app.generated_videos DROP COLUMN audio_check")
