"""A cast notice may run as long as its clip: up to 1800 seconds (JPANEL_CAST_PLAN.md K3).

A notice with sound or motion is cast as a clip that plays to its end, so its `seconds` is the
clip's length (deploy/cast/gate.py MAX_MEDIA_S), not the 300 a still notice is held to. The
still notice's bound stays where it was enforced, in `cast.service` and the sidecar.

No new table, so no new RLS surface.
"""

from __future__ import annotations

from alembic import op

revision = "0331"
down_revision = "0330"
branch_labels = None
depends_on = None


def _bound(top: int) -> None:
    op.execute("ALTER TABLE app.cast_notice DROP CONSTRAINT cast_notice_seconds_check")
    op.execute(
        "ALTER TABLE app.cast_notice ADD CONSTRAINT cast_notice_seconds_check"
        f" CHECK (seconds BETWEEN 5 AND {top})"
    )


def upgrade() -> None:
    _bound(1800)


def downgrade() -> None:
    op.execute("UPDATE app.cast_notice SET seconds = 300 WHERE seconds > 300")
    _bound(300)
