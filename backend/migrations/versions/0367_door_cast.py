"""`door_cast`: a door visit casts itself, and every live cast is camera Activity.

docs/plans/LAN_CAMERAS_PLAN.md W3e. Owner, 2026-12-22: a person at the front door goes live on
the TVs its Detection settings pick, with no card, and every live cast (by hand, by jerv or by
that switch) shows in the camera's Activity with the TV and how long it ran.

- `app.cast_notice.sender` takes 'motion', the door's own switch.
- `app.camera_activity.kind` takes 'cast'.

The settings themselves are JSON (`DetectionSettings.cast_live`, `cast_tvs`), so need no
column. RLS is unchanged: both tables stay owner only.

Revision ID: 0367
Revises: 0366
Create Date: 2026-12-23
"""

from alembic import op

revision = "0367"
down_revision = "0366"
branch_labels = None
depends_on = None

_SENDER = "^(jerv|ops|owner|debug|{extra}workflow:[a-z0-9][a-z0-9_.-]{{0,47}})$"


def _sender(extra: str) -> None:
    op.execute("ALTER TABLE app.cast_notice DROP CONSTRAINT cast_notice_sender_check")
    op.execute(
        "ALTER TABLE app.cast_notice ADD CONSTRAINT cast_notice_sender_check"
        f" CHECK (sender ~ '{_SENDER.format(extra=extra)}')"
    )


def _kinds(kinds: str) -> None:
    op.execute("ALTER TABLE app.camera_activity DROP CONSTRAINT camera_activity_kind_check")
    op.execute(
        "ALTER TABLE app.camera_activity ADD CONSTRAINT camera_activity_kind_check"
        f" CHECK (kind IN ({kinds}))"
    )


def upgrade() -> None:
    _sender("motion|")
    _kinds("'look', 'move', 'cast'")


def downgrade() -> None:
    # The older settings model forbids unknown keys and reads a value it refuses as the
    # defaults (detection off): strip the new ones so a rollback keeps every camera armed.
    op.execute(
        "UPDATE app.camera_motion_settings SET settings = settings - 'cast_live' - 'cast_tvs'"
    )
    op.execute("DELETE FROM app.camera_activity WHERE kind = 'cast'")
    _kinds("'look', 'move'")
    op.execute("DELETE FROM app.cast_notice WHERE sender = 'motion'")
    _sender("")
