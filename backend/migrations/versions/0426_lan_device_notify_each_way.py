"""A watched device's push, each way on its own switch.

docs/plans/LAN_DEVICES_PLAN.md L6. The owner, 2026-12-29: "I want options for push on off and
on network separate." `app.lan_devices.notify` becomes `notify_offline` (it left the Wi-Fi)
and `notify_online` (it is back on it), each copied from `notify` so a device pushes as it
did until the owner changes one. New rows default to both on. The table's RLS policy names
no column, so it stands as it is.

Revision ID: 0426
Revises: 0425
Create Date: 2026-12-29
"""

from alembic import op

revision = "0426"
down_revision = "0425"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE app.lan_devices"
        " ADD COLUMN notify_offline boolean NOT NULL DEFAULT true,"
        " ADD COLUMN notify_online boolean NOT NULL DEFAULT true"
    )
    op.execute("UPDATE app.lan_devices SET notify_offline = notify, notify_online = notify")
    op.execute("ALTER TABLE app.lan_devices DROP COLUMN notify")


def downgrade() -> None:
    # Either way on is the one switch on: a device pushing at all keeps pushing.
    op.execute("ALTER TABLE app.lan_devices ADD COLUMN notify boolean NOT NULL DEFAULT false")
    op.execute("UPDATE app.lan_devices SET notify = notify_offline OR notify_online")
    op.execute("ALTER TABLE app.lan_devices DROP COLUMN notify_offline, DROP COLUMN notify_online")
