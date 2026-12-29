"""The Minecraft bot persona: `minecraft_bot` admitted by the agent and task CHECKs.

A bot goal (docs/plans/MINECRAFT_BOT_PLAN.md §B2) is one headless turn in its own session,
so its name must be admitted by the two agent CHECKs, last widened by 0376. It is
engine-only, like the reviewer, and adds no table: its runs are `app.runs` rows of that
session, read back under the owner's RLS.

Revision ID: 0422
Revises: 0421
Create Date: 2026-12-29
"""

from alembic import op

revision = "0422"
down_revision = "0421"
branch_labels = None
depends_on = None

_AGENTS = (
    "'curator', 'teacher', 'jerv', 'archivist', 'research', 'review', 'summarize',"
    " 'research_library', 'review_library', 'research_deep', 'research_reports',"
    " 'review_reports', 'research_scout', 'research_fetch', 'jmolt', 'jmolt_observer',"
    " 'note_ingest', 'minecraft_dave', 'coder', 'traveller_rules', 'builder',"
    " 'jerv_light', 'reviewer'"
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
    _set_agent_checks(_AGENTS + ", 'minecraft_bot'")


def downgrade() -> None:
    op.execute("DELETE FROM app.tasks WHERE agent = 'minecraft_bot'")
    op.execute("DELETE FROM app.agent_sessions WHERE agent = 'minecraft_bot'")
    _set_agent_checks(_AGENTS)
