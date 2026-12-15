"""`video_drafts.origin`: which tool started a draft, so check_video's hourly bound counts its
own new pages and not read_video's copies of finished videos.

A column rather than a rule over the other rows: read_video's copy starts as a rendered
video's page, but once revised it matches nothing, and a check_video page can match a video
byte for byte (the same recipe again). Only the tool knows which it was, so it says so. Rows
from before this read as 'check', the stricter count. INSERT is the table's grant already and
the value is never updated, so no grant changes; the table's row-level policy covers it.

Revision ID: 0310
Revises: 0309
Create Date: 2026-12-15
"""

from alembic import op

revision = "0310"
down_revision = "0309"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE app.video_drafts ADD COLUMN origin text NOT NULL DEFAULT 'check'"
        " CHECK (origin IN ('check', 'read'))"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE app.video_drafts DROP COLUMN IF EXISTS origin")
