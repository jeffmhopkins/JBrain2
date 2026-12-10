"""The Traveller rules persona: `traveller_rules` admitted by the agent and task CHECKs.

The owner's Traveller rules companion (owner, 2026-12-10) is a persona like any other, picked
from Research's new-chat list, so its sessions (and a task run as it) need its name admitted by
the two agent CHECKs, last widened by 0280. It adds no table: its tools read the RPG tables of
0281-0287, which stay owner-only with FORCE row-level security.

Revision ID: 0288
Revises: 0287
Create Date: 2026-12-10
"""

from alembic import op

revision = "0288"
down_revision = "0287"
branch_labels = None
depends_on = None

_AGENTS = (
    "'curator', 'teacher', 'jerv', 'archivist', 'research', 'review', 'summarize',"
    " 'research_library', 'review_library', 'research_deep', 'research_reports',"
    " 'review_reports', 'research_scout', 'research_fetch', 'jmolt', 'jmolt_observer',"
    " 'note_ingest', 'minecraft_dave', 'coder'"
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
    _set_agent_checks(_AGENTS + ", 'traveller_rules'")


def downgrade() -> None:
    op.execute("DELETE FROM app.tasks WHERE agent = 'traveller_rules'")
    op.execute("DELETE FROM app.agent_sessions WHERE agent = 'traveller_rules'")
    _set_agent_checks(_AGENTS)
