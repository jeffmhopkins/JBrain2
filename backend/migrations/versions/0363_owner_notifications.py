"""The owner's notification outbox, and how far each phone has read it.

docs/archive/OWNER_NOTIFICATIONS_PLAN.md N1. Until now a notification lived only in memory and
was lost when no phone was connected. Each one is now a row, and a phone that reconnects asks
for the rows after the last one it acknowledged.

- `owner_notifications`: one row per event, numbered by `seq`. Pruned after 7 days by the
  outbox (`notify.outbox.RETAIN`), so it holds a week of catch-up at most.
- `owner_notify_cursors`: each enrolled phone's last acknowledged `seq`. It goes with the
  phone: deleting the device deletes its cursor.

RLS: owner only on both. Nothing but the owner's own server and phones reads these.

Revision ID: 0363
Revises: 0362
Create Date: 2026-12-22
"""

from alembic import op

revision = "0363"
down_revision = "0362"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.owner_notifications (
            seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            id uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(),
            kind text NOT NULL CHECK (kind ~ '^[a-z_]{1,64}$'),
            channel text NOT NULL CHECK (channel ~ '^[a-z_]{1,32}$'),
            title text NOT NULL CHECK (octet_length(title) <= 512),
            body text NOT NULL CHECK (octet_length(body) <= 4000),
            ref text NOT NULL DEFAULT '' CHECK (octet_length(ref) <= 256),
            open text NOT NULL DEFAULT '' CHECK (octet_length(open) <= 160),
            collapse text NOT NULL DEFAULT '' CHECK (octet_length(collapse) <= 160),
            private boolean NOT NULL DEFAULT false,
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX owner_notifications_created ON app.owner_notifications (created_at)")
    op.execute(
        """
        CREATE TABLE app.owner_notify_cursors (
            device_id uuid PRIMARY KEY REFERENCES app.owner_devices(id) ON DELETE CASCADE,
            acked_seq bigint NOT NULL DEFAULT 0 CHECK (acked_seq >= 0),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    for table in ("owner_notifications", "owner_notify_cursors"):
        op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE app.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_owner ON app.{table} "
            "USING (app.is_owner()) WITH CHECK (app.is_owner())"
        )
    op.execute("GRANT SELECT, INSERT, DELETE ON app.owner_notifications TO jbrain_app")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.owner_notify_cursors TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.owner_notify_cursors")
    op.execute("DROP TABLE app.owner_notifications")
