"""The phones' trail, and the box's own dictation timings, kept through a box update.

`jbrain.phone_trail` held the trail in memory, and the phone forgets each line once the box has
it, so an Ops → Update, which the owner runs several times a day, threw away exactly the
dictations being asked about. Each line is now also a row here, read back when the api starts,
and pruned at a week by the worker.

Timings and events only: the app's lines carry counts, durations and reasons, never what was
said, and are scrubbed of links and tokens before they are stored (jbrain.phone_trail.scrub).

Owner-only RLS (device telemetry is not domain data), matching app.model_calls.

Revision ID: 0419
Revises: 0418
Create Date: 2026-12-28
"""

from alembic import op

revision = "0419"
down_revision = "0418"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.phone_trail (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            device text NOT NULL,
            label text NOT NULL DEFAULT '',
            at timestamptz NOT NULL,
            received_at timestamptz NOT NULL DEFAULT now(),
            event text NOT NULL,
            seq bigint,
            app_version integer,
            fields jsonb NOT NULL DEFAULT '{}'::jsonb
        )
        """
    )
    # The start-up read and the prune both walk by arrival.
    op.execute("CREATE INDEX phone_trail_received_idx ON app.phone_trail (received_at)")
    op.execute("ALTER TABLE app.phone_trail ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.phone_trail FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY phone_trail_owner ON app.phone_trail
        USING (app.is_owner()) WITH CHECK (app.is_owner())
        """
    )
    op.execute("GRANT SELECT, INSERT, DELETE ON app.phone_trail TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.phone_trail")
