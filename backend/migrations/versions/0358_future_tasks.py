"""Future tasks: a chat books work for later, as a `chat_reminders` row of `kind = 'task'`.

The owner asked for "a scheduled task for future things, kind of like a reminder but in the
future" (2026-12-22, docs/plans/FUTURE_TASKS_PLAN.md). A future task reuses the reminder row:
its claim stamps, its series columns (0336), the session cascade, the retention hold and the
`has_domain_scope` policy, which covers the new columns with no change. Every reminder path
filters on `kind = 'reminder'`, so a task row is never pinged or claimed by them.

An asks-first task is a row with `proposed_at` set and `approved_at` null. `late_until` is the
last moment a run may still start, `attempts`/`last_error` its one retry, and
`finished_at`/`run_id`/`outcome` what became of it. On `agent_sessions`, the chat's Settings
pair: whether jerv may schedule here (`future_tasks_policy`) and whether its rows show on the
Tasks page (`future_tasks_listed`), both riding that table's existing policy. The partial index
serves the box-wide and per-chat budget reads.

Revision ID: 0358
Revises: 0357
Create Date: 2026-12-22
"""

from alembic import op

revision = "0358"
down_revision = "0357"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.chat_reminders
            ADD COLUMN kind text NOT NULL DEFAULT 'reminder'
                CHECK (kind IN ('reminder', 'task')),
            ADD COLUMN title text,
            ADD COLUMN set_by text NOT NULL DEFAULT 'turn'
                CHECK (set_by IN ('owner_turn', 'turn', 'owner_ui')),
            ADD COLUMN proposed_at timestamptz,
            ADD COLUMN approved_at timestamptz,
            ADD COLUMN late_until timestamptz,
            ADD COLUMN attempts smallint NOT NULL DEFAULT 0,
            ADD COLUMN last_error text,
            ADD COLUMN finished_at timestamptz,
            ADD COLUMN run_id uuid,
            ADD COLUMN outcome text CHECK (outcome IN ('done', 'failed', 'missed', 'skipped')),
            ADD COLUMN notify_done boolean NOT NULL DEFAULT true,
            ADD CONSTRAINT chat_reminders_task_title CHECK (
                kind <> 'task' OR (title IS NOT NULL AND length(title) BETWEEN 1 AND 80)
            )
        """
    )
    op.execute(
        "CREATE INDEX chat_reminders_kind_open_idx ON app.chat_reminders (kind, fire_at)"
        " WHERE fired_at IS NULL AND canceled_at IS NULL"
    )
    op.execute(
        """
        ALTER TABLE app.agent_sessions
            ADD COLUMN future_tasks_policy text NOT NULL DEFAULT 'yes'
                CHECK (future_tasks_policy IN ('ask', 'yes', 'never')),
            ADD COLUMN future_tasks_listed boolean NOT NULL DEFAULT true
        """
    )


def downgrade() -> None:
    # Without its kind a task row would read as a reminder, and every reminder path would
    # ping it and run its note as a turn.
    op.execute("DELETE FROM app.chat_reminders WHERE kind = 'task'")
    op.execute(
        """
        ALTER TABLE app.agent_sessions
            DROP COLUMN future_tasks_policy,
            DROP COLUMN future_tasks_listed
        """
    )
    op.execute("DROP INDEX app.chat_reminders_kind_open_idx")
    op.execute(
        """
        ALTER TABLE app.chat_reminders
            DROP CONSTRAINT chat_reminders_task_title,
            DROP COLUMN kind,
            DROP COLUMN title,
            DROP COLUMN set_by,
            DROP COLUMN proposed_at,
            DROP COLUMN approved_at,
            DROP COLUMN late_until,
            DROP COLUMN attempts,
            DROP COLUMN last_error,
            DROP COLUMN finished_at,
            DROP COLUMN run_id,
            DROP COLUMN outcome,
            DROP COLUMN notify_done
        """
    )
