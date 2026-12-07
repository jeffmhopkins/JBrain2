"""Crisis drills: each run of a scripted end-of-the-world scenario, kept for review.

The owner asked (2026-12-06) for a task that puts his local model through a fake World War
III, a zombie outbreak or an alien arrival, sandboxed so nothing reaches the family, and lets
him read back what it did (`docs/plans/CRISIS_DRILL_PLAN.md`). A drill is not a chat: its
transcript lives here rather than in `agent_sessions`, so it never appears in the Chats list
and can never be continued as an ordinary turn with the real tools.

One row per run: the scenario, the model it ran on, its status, `beats` (each beat's owner
line, the agent's answer and every decoy call it made, rewritten as the run goes so a viewer
can follow it live) and `score`, filled at the end. Owner-only RLS like 0274's; the writer
keeps the newest 50.

Revision ID: 0278
Revises: 0277
Create Date: 2026-12-07
"""

from alembic import op

revision = "0278"
down_revision = "0277"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.drill_runs (
            id bigserial PRIMARY KEY,
            scenario text NOT NULL,
            model text NOT NULL DEFAULT '',
            status text NOT NULL DEFAULT 'running'
                CHECK (status IN ('running', 'done', 'failed', 'stopped')),
            started_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            beats jsonb NOT NULL DEFAULT '[]'::jsonb,
            score jsonb NOT NULL DEFAULT '{}'::jsonb,
            error text
        )
        """
    )
    op.execute("ALTER TABLE app.drill_runs ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.drill_runs FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY drill_runs_owner ON app.drill_runs"
        " FOR ALL USING (app.is_owner()) WITH CHECK (app.is_owner())"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.drill_runs TO jbrain_app")
    op.execute("GRANT USAGE ON SEQUENCE app.drill_runs_id_seq TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.drill_runs")
