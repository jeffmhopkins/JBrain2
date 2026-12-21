"""The builder persona: `builder` admitted by the agent and task CHECKs.

A builder is a helper jerv starts with the making tools and more room
(docs/plans/BUILDER_AGENTS_PLAN.md B2). Each one runs in its own child session, so its name
must be admitted by the two agent CHECKs, last widened by 0288. It is engine-only (no owner
opens a builder chat), and it adds no table: what it makes goes on jerv's desk (0332).

Revision ID: 0333
Revises: 0332
Create Date: 2026-12-21
"""

from alembic import op

revision = "0333"
down_revision = "0332"
branch_labels = None
depends_on = None

_AGENTS = (
    "'curator', 'teacher', 'jerv', 'archivist', 'research', 'review', 'summarize',"
    " 'research_library', 'review_library', 'research_deep', 'research_reports',"
    " 'review_reports', 'research_scout', 'research_fetch', 'jmolt', 'jmolt_observer',"
    " 'note_ingest', 'minecraft_dave', 'coder', 'traveller_rules'"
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
    _set_agent_checks(_AGENTS + ", 'builder'")


def downgrade() -> None:
    op.execute("DELETE FROM app.tasks WHERE agent = 'builder'")
    op.execute("DELETE FROM app.agent_sessions WHERE agent = 'builder'")
    _set_agent_checks(_AGENTS)
