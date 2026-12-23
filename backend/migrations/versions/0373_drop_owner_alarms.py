"""Drop `owner_alarms` (0366), the phone's own alarms and timers.

The owner, 2026-12-23: "Delete the alarms, yes", then "if these are agent tools we only need
one, and it's agent based. I don't need a stop watch for me". The `alarm` tool, the Alarms
screen and the phone's ring are gone, and a timer is a reminder (`app.reminders`), so nothing
reads or writes this table. The desk panel's own alarms (0236) are a separate system and stay.

The downgrade restores the empty structure by running 0366 again. The rows cannot come back.

Revision ID: 0373
Revises: 0372
Create Date: 2026-12-23
"""

import importlib.util
from pathlib import Path

from alembic import op

revision = "0373"
down_revision = "0372"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP TABLE app.owner_alarms")
    op.execute("DROP FUNCTION app.owner_alarms_guard()")
    op.execute("DROP FUNCTION app.owner_alarms_lock()")
    op.execute("DROP SEQUENCE app.owner_alarm_version")


def downgrade() -> None:
    spec = importlib.util.spec_from_file_location(
        "owner_alarms_0366", Path(__file__).with_name("0366_owner_alarms.py")
    )
    assert spec is not None and spec.loader is not None
    before = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(before)
    before.upgrade()
