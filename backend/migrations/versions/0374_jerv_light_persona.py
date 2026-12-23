"""The jerv light persona: `jerv_light` admitted by the agent and task CHECKs.

jerv light is jerv on the owner's watch (docs/plans/WATCH_APP_PLAN.md W1): a spoken-answer
persona the voice route opens its Watch chat as. It is engine-only (no owner picks it), so the
task CHECK never sees it from the API, but both CHECKs carry one list (last widened by 0333). It
adds no table: its hand-off opens an ordinary jerv chat.

Revision ID: 0374
Revises: 0373
Create Date: 2026-12-23
"""

from alembic import op

revision = "0374"
down_revision = "0373"
branch_labels = None
depends_on = None

_AGENTS = (
    "'curator', 'teacher', 'jerv', 'archivist', 'research', 'review', 'summarize',"
    " 'research_library', 'review_library', 'research_deep', 'research_reports',"
    " 'review_reports', 'research_scout', 'research_fetch', 'jmolt', 'jmolt_observer',"
    " 'note_ingest', 'minecraft_dave', 'coder', 'traveller_rules', 'builder'"
)


def _set_agent_checks(agents: str) -> None:
    op.execute("ALTER TABLE app.agent_sessions DROP CONSTRAINT agent_sessions_agent_check")
    op.execute(
        "ALTER TABLE app.agent_sessions ADD CONSTRAINT agent_sessions_agent_check"
        f" CHECK (agent IN ({agents}))"
    )
    op.execute("ALTER TABLE app.tasks DROP CONSTRAINT tasks_agent_check")
    op.execute(
        f"ALTER TABLE app.tasks ADD CONSTRAINT tasks_agent_check CHECK (agent IN ({agents}))"
    )


def upgrade() -> None:
    _set_agent_checks(_AGENTS + ", 'jerv_light'")


def downgrade() -> None:
    op.execute("DELETE FROM app.tasks WHERE agent = 'jerv_light'")
    op.execute("DELETE FROM app.agent_sessions WHERE agent = 'jerv_light'")
    _set_agent_checks(_AGENTS)
