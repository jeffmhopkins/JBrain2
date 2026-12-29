"""The devices the owner watches on the home Wi-Fi, and when each was on it.

docs/plans/LAN_DEVICES_PLAN.md L2. `app.lan_devices` is one row per device the owner chose,
by its Wi-Fi (MAC) address: its name, the address it last answered on, how long it may miss
checks before it counts as offline, whether to push when it leaves or comes back, and its
current state. `app.lan_device_spans` is its history: one row per stretch it was online,
open while it still is. Only devices the owner added are ever written; nothing about any
other device on the network reaches the database.

Whether a household's phones are home is location data, so both take the location
firewall, as app.tile_sightings does: only a full owner reads or writes them.

Revision ID: 0423
Revises: 0422
Create Date: 2026-12-29
"""

from alembic import op

revision = "0423"
down_revision = "0422"
branch_labels = None
depends_on = None

_POLICY = "app.has_domain_scope(domain_code) AND app.is_full_owner()"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.lan_devices (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            domain_code text NOT NULL DEFAULT 'location' REFERENCES app.domains(code),
            name text NOT NULL CHECK (length(name) BETWEEN 1 AND 60),
            mac text NOT NULL UNIQUE CHECK (mac ~ '^[0-9a-f]{2}(:[0-9a-f]{2}){5}$'),
            last_ip inet,
            offline_after_s integer NOT NULL DEFAULT 300
                CHECK (offline_after_s BETWEEN 60 AND 86400),
            notify boolean NOT NULL DEFAULT false,
            online boolean,
            state_since timestamptz,
            last_seen_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE TABLE app.lan_device_spans (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            domain_code text NOT NULL DEFAULT 'location' REFERENCES app.domains(code),
            device_id uuid NOT NULL REFERENCES app.lan_devices(id) ON DELETE CASCADE,
            online_at timestamptz NOT NULL,
            last_seen_at timestamptz NOT NULL,
            offline_at timestamptz,
            closed_at timestamptz,
            CHECK (online_at <= last_seen_at),
            CHECK ((offline_at IS NULL) = (closed_at IS NULL))
        )
        """
    )
    op.execute(
        "CREATE INDEX lan_device_spans_recent ON app.lan_device_spans (device_id, online_at DESC)"
    )
    # One open stretch per device, so two overlapping checks (an update's restart) can't
    # open a second one and double-count the uptime.
    op.execute(
        "CREATE UNIQUE INDEX lan_device_spans_one_open ON app.lan_device_spans (device_id)"
        " WHERE closed_at IS NULL"
    )
    for table in ("lan_devices", "lan_device_spans"):
        op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE app.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_access ON app.{table} USING ({_POLICY}) WITH CHECK ({_POLICY})"
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON app.{table} TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.lan_device_spans")
    op.execute("DROP TABLE app.lan_devices")
