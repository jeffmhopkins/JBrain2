"""What a task's runs may do without asking, and which tool groups they get
(jbrain/tasks/allowances.py).

One JSONB document rather than a column per allowance, so the next allowance is a key, not a
migration. The empty document is "nothing allowed, every tool offered": exactly how every
existing task already runs.

Revision ID: 0348
Revises: 0347
Create Date: 2026-12-22
"""

from alembic import op

revision = "0348"
down_revision = "0347"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.tasks ADD COLUMN allowances jsonb NOT NULL DEFAULT '{}'::jsonb")


def downgrade() -> None:
    op.execute("ALTER TABLE app.tasks DROP COLUMN allowances")
