"""A plan's keep-going budget (docs/plans/JERV_PLANS_AND_TASKS_PLAN.md, P2).

An approved plan's auto-continuation chain was capped only by hop count. `chain_tokens` and
`chain_started_at` add a token and a wall-clock ceiling for the chain (reset whenever the
owner approves or writes), and `background` marks a plan the owner approved to run on its
own with the larger ceilings shown at Approve. All ride the existing owner-only row, so the
FORCE RLS on `agent_session_plans` governs them (no new table, no new policy).

Revision ID: 0297
Revises: 0296
Create Date: 2026-12-13
"""

from alembic import op

revision = "0297"
down_revision = "0296"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE app.agent_session_plans"
        " ADD COLUMN background boolean NOT NULL DEFAULT false,"
        " ADD COLUMN chain_tokens bigint NOT NULL DEFAULT 0,"
        " ADD COLUMN chain_started_at timestamptz"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE app.agent_session_plans"
        " DROP COLUMN IF EXISTS chain_started_at,"
        " DROP COLUMN IF EXISTS chain_tokens,"
        " DROP COLUMN IF EXISTS background"
    )
