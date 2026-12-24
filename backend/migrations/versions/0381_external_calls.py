"""Every call the box makes to an outside service (jbrain.external_calls).

The owner asked how often Tavily was used and the box could not say: the only trace was a log
line, and the api container's log holds minutes. One row per outside call (Tavily, Brave, the
weather and geocoding APIs, Gmail, GitHub, the public-records lookups...), kept two months by
the worker so a billing month and the one before it both fit.

Thin by design: the service, host, method and the path's shape, the status, the duration and
an error's class name. No header, body, query string or error message is ever stored.

Owner-only RLS (host telemetry is not domain data), matching app.model_calls.

Revision ID: 0381
Revises: 0380
Create Date: 2026-12-24
"""

from alembic import op

revision = "0381"
down_revision = "0380"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.external_calls (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            at timestamptz NOT NULL DEFAULT now(),
            service text NOT NULL,
            host text NOT NULL,
            method text NOT NULL DEFAULT '',
            path text NOT NULL DEFAULT '',
            status integer,
            ok boolean NOT NULL,
            error text NOT NULL DEFAULT '',
            duration_ms integer NOT NULL DEFAULT 0,
            source text NOT NULL DEFAULT ''
        )
        """
    )
    # The reads are a window, whole or for one service; the first index also serves the prune.
    op.execute("CREATE INDEX external_calls_at_idx ON app.external_calls (at DESC)")
    op.execute(
        "CREATE INDEX external_calls_service_at_idx ON app.external_calls (service, at DESC)"
    )
    op.execute("ALTER TABLE app.external_calls ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.external_calls FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY external_calls_owner ON app.external_calls
        USING (app.is_owner()) WITH CHECK (app.is_owner())
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.external_calls TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.external_calls")
