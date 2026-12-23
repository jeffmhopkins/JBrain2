"""The reviewer persona: `reviewer` admitted by the agent and task CHECKs.

A reviewer is a helper jerv starts to check one piece of work (a canvas render, a picture, a
desk file) and report, never edit it (owner 2026-12-23). Each one runs in its own child
session, so its name must be admitted by the two agent CHECKs, last widened by 0374. It is
engine-only, like the builder, and adds no table.

Revision ID: 0376
Revises: 0375
Create Date: 2026-12-23
"""

from alembic import op

revision = "0376"
down_revision = "0375"
branch_labels = None
depends_on = None

_AGENTS = (
    "'curator', 'teacher', 'jerv', 'archivist', 'research', 'review', 'summarize',"
    " 'research_library', 'review_library', 'research_deep', 'research_reports',"
    " 'review_reports', 'research_scout', 'research_fetch', 'jmolt', 'jmolt_observer',"
    " 'note_ingest', 'minecraft_dave', 'coder', 'traveller_rules', 'builder',"
    " 'jerv_light'"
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
    _set_agent_checks(_AGENTS + ", 'reviewer'")


def downgrade() -> None:
    op.execute("DELETE FROM app.tasks WHERE agent = 'reviewer'")
    op.execute("DELETE FROM app.agent_sessions WHERE agent = 'reviewer'")
    _set_agent_checks(_AGENTS)
