"""A model call names the turn it belongs to.

Box vitals grouped calls by what they were (feature, kind, label, model) across the whole
window, so fifty-nine unrelated debug calls read as one "assistant turn", and a real turn's
calls could not be told from another's (owner, 2026-12-22: "these indented agent calls are
actually all not just one agent call"). `turn` holds the run (`app.runs.id`) whose agent loop
made the call, set by the scope that starts the turn (jbrain.model_calls.about), empty for a
call no turn made. The page keys a card by it, and the peek reads a turn's calls by it, hence
the partial index. The peek also reads a finished turn's transcript by its run, which
`agent_turns` had indexed only by session, so that read gets an index too. The column rides
the owner-only row, so the FORCE RLS on `model_calls` governs it.

Revision ID: 0355
Revises: 0354
Create Date: 2026-12-22
"""

from alembic import op

revision = "0355"
down_revision = "0354"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.model_calls ADD COLUMN turn text NOT NULL DEFAULT ''")
    op.execute(
        "CREATE INDEX model_calls_turn_idx ON app.model_calls (turn, started_at) WHERE turn <> ''"
    )
    op.execute(
        "CREATE INDEX agent_turns_run_idx ON app.agent_turns (run_id, seq) WHERE run_id IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX app.agent_turns_run_idx")
    op.execute("DROP INDEX app.model_calls_turn_idx")
    op.execute("ALTER TABLE app.model_calls DROP COLUMN turn")
