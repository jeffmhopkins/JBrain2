"""A scheduled task may let its own runs search past chats, for 30 minutes from each run's start
(owner, 2026-12-22: the task's "Search my past chats" under Without asking).

The run writes its own already-answered ask (`answer = 'task'`, claimed by the run) instead of
the owner tapping Allow. The sessions policy honours it only while it is 30 minutes old or
younger, so the grant runs out in the database, not only in Python. Who may ask is unchanged
(`chat_search_ask_check`): a jerv chat the owner or his task started, not marked Never.

Revision ID: 0349
Revises: 0348
Create Date: 2026-12-22
"""

from alembic import op

revision = "0349"
down_revision = "0348"
branch_labels = None
depends_on = None

#: Kept beside `jbrain.agent.chat_search_asks.TASK_WINDOW`; a unit test holds them equal.
TASK_WINDOW = "30 minutes"


def _found_policy(task_clause: str) -> str:
    return f"""
    CREATE POLICY agent_sessions_chat_search ON app.agent_sessions FOR SELECT
    USING (
        app.auth_ctx() = 'chat_search'
        AND searchable
        AND agent = 'jerv'
        AND depth = 0
        AND parent_session_id IS NULL
        AND origin IN ('pwa', 'panel', 'task')
        AND domain_scopes <@ ARRAY['general']::text[]
        AND cardinality(subject_ids) = 0
        AND EXISTS (
            SELECT 1 FROM app.chat_search_asks a
            WHERE a.id::text = current_setting('app.principal_id', true)
              AND a.ended_at IS NULL
              AND a.session_id <> app.agent_sessions.id
              AND (
                  a.answer = 'chat'
                  OR (a.answer = 'once' AND a.claimed_run_id IS NOT NULL
                      AND a.answered_at > now() - interval '1 hour')
                  {task_clause}
              )
        )
    )
    """


# Claimed as well, as a once answer is: only the run that wrote it holds a task's ask.
_TASK = (
    "OR (a.answer = 'task' AND a.claimed_run_id IS NOT NULL"
    f" AND a.answered_at > now() - interval '{TASK_WINDOW}')"
)


def _answers(values: str) -> None:
    op.execute("ALTER TABLE app.chat_search_asks DROP CONSTRAINT chat_search_asks_answer_check")
    op.execute(
        "ALTER TABLE app.chat_search_asks ADD CONSTRAINT chat_search_asks_answer_check"
        f" CHECK (answer IN ({values}))"
    )


def upgrade() -> None:
    _answers("'once', 'chat', 'no', 'task'")
    op.execute("DROP POLICY agent_sessions_chat_search ON app.agent_sessions")
    op.execute(_found_policy(_TASK))


def downgrade() -> None:
    op.execute("DELETE FROM app.chat_search_asks WHERE answer = 'task'")
    _answers("'once', 'chat', 'no'")
    op.execute("DROP POLICY agent_sessions_chat_search ON app.agent_sessions")
    op.execute(_found_policy(""))
