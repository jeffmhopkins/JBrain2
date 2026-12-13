"""A plan's structured tasks (docs/plans/JERV_PLANS_AND_TASKS_PLAN.md, P1).

`title` and `tasks` let jerv write a plan as tasks with sub-tasks, each carrying its status,
a one-line result and its own times, instead of a Markdown checklist found by regex. When
`tasks` is set it is the plan's truth and `body` is rendered from it, so the continuation
loop and every older reader of `body` keep working; NULL is an older Markdown-only plan.
Both ride the existing owner-only row, so the FORCE RLS on `agent_session_plans` governs
them (no new table, no new policy). `approved_snapshot` holds what the owner approved
(title, and each task's id and title), so a later rewrite that strays from it goes back
for approval however it got there.

Revision ID: 0296
Revises: 0295
Create Date: 2026-12-13
"""

from alembic import op

revision = "0296"
down_revision = "0295"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.agent_session_plans ADD COLUMN title text")
    op.execute("ALTER TABLE app.agent_session_plans ADD COLUMN tasks jsonb")
    op.execute("ALTER TABLE app.agent_session_plans ADD COLUMN approved_snapshot jsonb")


def downgrade() -> None:
    op.execute("ALTER TABLE app.agent_session_plans DROP COLUMN IF EXISTS approved_snapshot")
    op.execute("ALTER TABLE app.agent_session_plans DROP COLUMN IF EXISTS tasks")
    op.execute("ALTER TABLE app.agent_session_plans DROP COLUMN IF EXISTS title")
