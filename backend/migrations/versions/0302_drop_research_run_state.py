"""Drop the deepest-research checkpoint table (docs/plans/JERV_PLANS_AND_TASKS_PLAN.md P4).

`deepest_research` is gone, and with it the only reader and writer of
`app.research_run_state` (0147). The old process's shutdown drain cancels any run still in
flight and posts its stopped notice into the chat before this deploy's process starts, and the
new process has no resume, so nothing is left half-run.

The downgrade recreates the table empty, as 0147 made it.

Revision ID: 0302
Revises: 0301
Create Date: 2026-12-14
"""

from alembic import op

revision = "0302"
down_revision = "0301"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP TABLE IF EXISTS app.research_run_state")


def downgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.research_run_state (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            run_id text NOT NULL,
            session_id uuid,
            question text NOT NULL,
            status text NOT NULL DEFAULT 'running'
                CHECK (status IN ('running', 'done', 'failed', 'cancelled')),
            round integer NOT NULL DEFAULT 0,
            ceiling_tokens bigint NOT NULL DEFAULT 0,
            wall_clock_deadline timestamptz,
            spent_tokens bigint NOT NULL DEFAULT 0,
            agents_spawned integer NOT NULL DEFAULT 0,
            state jsonb NOT NULL DEFAULT '{}'::jsonb,
            resumed_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            domain_code text NOT NULL DEFAULT 'external' REFERENCES app.domains(code),
            UNIQUE (run_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX research_run_state_status_idx ON app.research_run_state (status, updated_at)"
    )
    op.execute("ALTER TABLE app.research_run_state ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.research_run_state FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY research_run_state_domain ON app.research_run_state
        USING (app.has_domain_scope(domain_code))
        WITH CHECK (app.has_domain_scope(domain_code))
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.research_run_state TO jbrain_app")
