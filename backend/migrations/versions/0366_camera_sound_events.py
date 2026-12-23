"""Camera motion events heard rather than seen: `source` 'sound'.

docs/plans/DOOR_TALK_PLAN.md A2. The ear (`cameras/ear.py`) runs the motion pipeline on a
knock, a doorbell or speech the camera's microphone heard; its events say so. Nothing heard
is stored: the event keeps the label and the score, as a detection's class and confidence.

Revision ID: 0366
Revises: 0365
Create Date: 2026-12-23
"""

from alembic import op

revision = "0366"
down_revision = "0365"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE app.camera_motion_events DROP CONSTRAINT camera_motion_events_source_check"
    )
    op.execute(
        "ALTER TABLE app.camera_motion_events ADD CONSTRAINT camera_motion_events_source_check"
        " CHECK (source IN ('webhook', 'stream', 'sound'))"
    )


def downgrade() -> None:
    op.execute("DELETE FROM app.camera_motion_events WHERE source = 'sound'")
    op.execute(
        "ALTER TABLE app.camera_motion_events DROP CONSTRAINT camera_motion_events_source_check"
    )
    op.execute(
        "ALTER TABLE app.camera_motion_events ADD CONSTRAINT camera_motion_events_source_check"
        " CHECK (source IN ('webhook', 'stream'))"
    )
