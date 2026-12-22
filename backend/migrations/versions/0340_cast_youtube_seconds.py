"""A cast notice may stay up as long as a YouTube video: up to 43200 seconds (JPANEL_CAST_PLAN.md
"YouTube").

A YouTube cast plays in the TV's own YouTube app, live streams included, so its `seconds` is
not a length the box knows: it is the ceiling on when the box quits it, if it is still our video
on the screen (deploy/cast/gate.py MAX_YOUTUBE_S). A launch's coverage runs for hours. The still
notice's and the clip's bounds stay where they are enforced, in `cast.service` and the sidecar.

Revision 0341 under its first filename: it shipped as a second 0340 beside chat retention's,
and CI refuses a deleted revision file, so only its ids moved.

No new table, so no new RLS surface.
"""

from __future__ import annotations

from alembic import op

revision = "0341"
down_revision = "0340"
branch_labels = None
depends_on = None


def _bound(top: int) -> None:
    op.execute("ALTER TABLE app.cast_notice DROP CONSTRAINT cast_notice_seconds_check")
    op.execute(
        "ALTER TABLE app.cast_notice ADD CONSTRAINT cast_notice_seconds_check"
        f" CHECK (seconds BETWEEN 5 AND {top})"
    )


def upgrade() -> None:
    _bound(43200)


def downgrade() -> None:
    op.execute("UPDATE app.cast_notice SET seconds = 1800 WHERE seconds > 1800")
    _bound(1800)
